import fs from "node:fs";
import path from "node:path";

import ts from "typescript";
import { describe, expect, it } from "vitest";

/**
 * Route contract check for hand-typed API calls (audit item 10).
 *
 * Most frontend calls still spell out their path and method by hand instead of
 * using the generated client. This test reads every `apiFetch` / `apiFetchBlob`
 * call in `src/lib/api` and checks that the method and path exist in the
 * committed OpenAPI snapshot (`generated/openapi.json`, kept current by
 * `npm run api:check`). A renamed, removed or method-changed backend route then
 * fails here instead of at runtime. Response shapes are not checked.
 */

const API_DIR = path.resolve(__dirname);
const METHODS = new Set(["GET", "POST", "PUT", "PATCH", "DELETE"]);

type Call = { file: string; line: number; method: string; path: string };

const normalize = (p: string) => p.replace(/\{[^}]*\}/g, "{}").replace(/\/$/, "") || "/";

function openApiOperations(): Set<string> {
  const spec = JSON.parse(fs.readFileSync(path.join(API_DIR, "generated/openapi.json"), "utf8")) as {
    paths: Record<string, Record<string, unknown>>;
  };
  const ops = new Set<string>();
  for (const [route, item] of Object.entries(spec.paths)) {
    for (const method of Object.keys(item)) {
      if (METHODS.has(method.toUpperCase())) ops.add(`${method.toUpperCase()} ${normalize(route)}`);
    }
  }
  return ops;
}

/** Path text of a literal or template; `${...}` becomes `{}`. Null when not statically known. */
function pathOf(node: ts.Expression | undefined): string | null {
  if (!node) return null;
  if (ts.isStringLiteral(node) || ts.isNoSubstitutionTemplateLiteral(node)) return node.text;
  if (ts.isTemplateExpression(node)) {
    return node.head.text + node.templateSpans.map((span) => `{}${span.literal.text}`).join("");
  }
  return null;
}

function methodOf(options: ts.Expression | undefined): string {
  if (!options) return "GET";
  if (!ts.isObjectLiteralExpression(options)) return "UNKNOWN";
  let method = "GET";
  for (const prop of options.properties) {
    if (ts.isSpreadAssignment(prop)) continue; // spreads here only carry query/signal
    if (!ts.isPropertyAssignment(prop) || prop.name.getText() !== "method") continue;
    method = ts.isStringLiteral(prop.initializer) ? prop.initializer.text.toUpperCase() : "UNKNOWN";
  }
  return method;
}

function sourceFiles(): string[] {
  return fs
    .readdirSync(API_DIR)
    .filter((f) => f.endsWith(".ts") && !f.endsWith(".test.ts") && !["client.ts", "validated-fetch.ts"].includes(f))
    .map((f) => path.join(API_DIR, f));
}

function collect(): { calls: Call[]; unresolved: string[] } {
  const calls: Call[] = [];
  const unresolved: string[] = [];
  for (const file of sourceFiles()) {
    const sf = ts.createSourceFile(file, fs.readFileSync(file, "utf8"), ts.ScriptTarget.Latest, true);
    const rel = path.relative(path.resolve(API_DIR, "../../.."), file);

    // Local helpers such as `const post = (url, body) => apiFetch(url, { method: "POST" })`:
    // record which parameter is the path, then resolve it at each helper call site.
    const helpers = new Map<string, { paramIndex: number; method: string }>();
    const helperPaths = new Map<string, (id: ts.Expression | undefined, tail: ts.Expression | undefined) => string | null>();

    for (const stmt of sf.statements) {
      if (!ts.isVariableStatement(stmt)) continue;
      for (const decl of stmt.declarationList.declarations) {
        if (!ts.isIdentifier(decl.name) || !decl.initializer) continue;
        const init = decl.initializer;
        if (!ts.isArrowFunction(init)) continue;
        // `const path = (id, tail = "") => \`/research/ideas/${...}${tail}\``: the id is a path
        // parameter and `tail` is a literal suffix supplied at the call site.
        if (decl.name.text === "path" && ts.isTemplateExpression(init.body)) {
          const body = init.body;
          helperPaths.set("path", (_id, tail) => {
            if (body.templateSpans.length !== 2) return null;
            const suffix =
              tail === undefined
                ? ""
                : ts.isStringLiteral(tail) || ts.isNoSubstitutionTemplateLiteral(tail)
                  ? tail.text
                  : pathOf(tail);
            if (suffix === null) return null;
            return `${body.head.text}{}${body.templateSpans[0].literal.text}${suffix}${body.templateSpans[1].literal.text}`;
          });
        }
        const params = init.parameters.map((p) => p.name.getText());
        const findCall = (n: ts.Node): ts.CallExpression | undefined => {
          if (ts.isCallExpression(n) && ts.isIdentifier(n.expression) && n.expression.text === "apiFetch") return n;
          return ts.forEachChild(n, findCall);
        };
        const inner = findCall(init.body);
        if (inner && inner.arguments[0] && ts.isIdentifier(inner.arguments[0])) {
          const paramIndex = params.indexOf(inner.arguments[0].text);
          if (paramIndex >= 0) helpers.set(decl.name.text, { paramIndex, method: methodOf(inner.arguments[1]) });
        }
      }
    }

    const resolveArg = (arg: ts.Expression | undefined): string | null => {
      const direct = pathOf(arg);
      if (direct !== null) return direct;
      if (arg && ts.isCallExpression(arg) && ts.isIdentifier(arg.expression) && helperPaths.has(arg.expression.text)) {
        return helperPaths.get(arg.expression.text)!(arg.arguments[0], arg.arguments[1]);
      }
      return null;
    };

    const visit = (n: ts.Node) => {
      if (ts.isCallExpression(n) && ts.isIdentifier(n.expression)) {
        const name = n.expression.text;
        const line = sf.getLineAndCharacterOfPosition(n.getStart()).line + 1;
        if (name === "apiFetch" || name === "apiFetchBlob") {
          const p = resolveArg(n.arguments[0]);
          const method = name === "apiFetchBlob" ? "GET" : methodOf(n.arguments[1]);
          // The helper body itself (`apiFetch(url, ...)`) is resolved at its call sites.
          const insideHelper = [...helpers.keys()].length > 0 && ts.isIdentifier(n.arguments[0]!);
          if (!insideHelper) {
            if (p === null) unresolved.push(`${rel}:${line} ${n.arguments[0]?.getText() ?? ""}`);
            else calls.push({ file: rel, line, method, path: p });
          }
        } else if (helpers.has(name)) {
          const helper = helpers.get(name)!;
          const p = resolveArg(n.arguments[helper.paramIndex]);
          if (p === null) unresolved.push(`${rel}:${line} ${n.getText().slice(0, 80)}`);
          else calls.push({ file: rel, line, method: helper.method, path: p });
        }
      }
      ts.forEachChild(n, visit);
    };
    visit(sf);
  }
  return { calls, unresolved };
}

/** `${suffix}` holding a query string is glued to the last segment: `/lessons/candidates{}`. */
function stripQuerySuffix(p: string): string {
  const noQuery = p.split("?")[0];
  return noQuery.replace(/([^/{}])\{\}$/, "$1");
}

/**
 * Known mismatches, kept explicit so any new one fails. Remove an entry when it is fixed.
 * - GET /human-vs-system/{}/analyze: the backend route is POST (frontend/src/lib/api/index.ts,
 *   `humanVsSystem.analyze`, no caller in the app today).
 */
const KNOWN_MISMATCHES = new Set(["GET /human-vs-system/{}/analyze"]);

describe("hand-typed API routes match the OpenAPI snapshot", () => {
  const ops = openApiOperations();
  const { calls, unresolved } = collect();

  it("finds the hand-typed calls", () => {
    expect(calls.length).toBeGreaterThan(250);
  });

  it("resolves every call path statically", () => {
    expect(unresolved).toEqual([]);
  });

  it("every hand-typed method and path exists in the backend OpenAPI", () => {
    const missing = calls
      .map((c) => ({ ...c, key: `${c.method} ${normalize(stripQuerySuffix(c.path))}` }))
      .filter((c) => !ops.has(c.key) && !KNOWN_MISMATCHES.has(c.key))
      .map((c) => `${c.file}:${c.line} ${c.key}`);
    expect(missing).toEqual([]);
  });

  it("known mismatches are still present (drop them from the list once fixed)", () => {
    const keys = new Set(calls.map((c) => `${c.method} ${normalize(stripQuerySuffix(c.path))}`));
    for (const known of KNOWN_MISMATCHES) {
      expect(keys.has(known) && !ops.has(known)).toBe(true);
    }
  });
});
