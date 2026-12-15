import { cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import type { CanonicalJournalTradeListItem } from "@/lib/api/types";
import { expectNoIdentifiers } from "@/test/no-identifiers";

import { JournalTradesTable } from "./JournalTradesTable";

const base: CanonicalJournalTradeListItem = {
  id: "t-win",
  symbol: "BTCUSDT",
  timeframe: "15m",
  direction: "long",
  status: "closed",
  result: "win",
  source: "paper_execution",
  exchange: "BLOFIN_DEMO",
  execution_lifecycle_id: "life",
  strategy_label: "Nested",
  entry_time: "2026-11-01T10:00:00Z",
  exit_time: "2026-11-01T12:00:00Z",
  entry_price: "67000.12345678",
  exit_price: "67500.5",
  fees: "0.12345678",
  net_pnl: "12.5",
};

const trades: CanonicalJournalTradeListItem[] = [
  base,
  { ...base, id: "t-loss", symbol: "ETHUSDT", direction: "short", source: "blofin_demo_manual", net_pnl: "-3.25" },
  {
    ...base,
    id: "t-open",
    symbol: "SOLUSDT",
    status: "open",
    source: "manual_demo_test",
    strategy_label: null,
    exit_time: null,
    exit_price: null,
    fees: null,
    net_pnl: null,
  },
];

afterEach(cleanup);

describe("JournalTradesTable", () => {
  it("renders one row per trade with entry, exit, fees and net P&L", () => {
    render(<JournalTradesTable trades={trades} onOpen={() => {}} />);
    const table = screen.getByTestId("data-table");
    expect(within(table).getAllByRole("columnheader").map((h) => h.textContent)).toEqual([
      "Date", "Coin", "Side", "By", "Entry", "Exit", "Fees", "Net P&L", "Journal",
    ]);
    const win = screen.getByTestId("data-table-row-t-win");
    expect(within(win).getByText("BTCUSDT")).toBeInTheDocument();
    expect(within(win).getByText("Nested")).toBeInTheDocument();
    expect(within(win).getByText("Long")).toBeInTheDocument();
    expect(within(win).getByText("Bot")).toBeInTheDocument();
    expect(within(win).getByTestId("trade-fees")).toHaveTextContent("0.12");
    expect(win).not.toHaveTextContent("12345678");
    expect(within(screen.getByTestId("data-table-row-t-loss")).getByText("Mine")).toBeInTheDocument();
    expect(within(screen.getByTestId("data-table-row-t-open")).getByText("Open")).toBeInTheDocument();
    expectNoIdentifiers();
  });

  it("colours only signed P&L and shows a dash when there is none", () => {
    render(<JournalTradesTable trades={trades} onOpen={() => {}} />);
    const win = within(screen.getByTestId("data-table-row-t-win")).getByTestId("trade-net-pnl");
    const loss = within(screen.getByTestId("data-table-row-t-loss")).getByTestId("trade-net-pnl");
    expect(win).toHaveTextContent("+12.50");
    expect(win).toHaveClass("text-positive");
    expect(loss).toHaveTextContent("−3.25");
    expect(loss).toHaveClass("text-negative");
    const open = screen.getByTestId("data-table-row-t-open");
    expect(within(open).queryByTestId("trade-net-pnl")).not.toBeInTheDocument();
    expect(within(open).getByText("No strategy")).toBeInTheDocument();
  });

  it("shows a readable label for a bot trade whose strategy name came from its version", () => {
    const bot = {
      ...base,
      id: "t-bot",
      symbol: "BTCUSDT",
      direction: "short" as const,
      timeframe: "15m",
      strategy_label: "Nested BTCUSDT short 15m 49ae657c4173",
    };
    render(<JournalTradesTable trades={[bot]} onOpen={() => {}} />);
    const row = screen.getByTestId("data-table-row-t-bot");
    expect(within(row).getByText("Nested · BTC short · 15m")).toBeInTheDocument();
    expect(within(row).queryByText("No strategy")).not.toBeInTheDocument();
    expectNoIdentifiers();
  });

  it("links every row to its journal page with a 44px target and remembers before navigation", () => {
    const onOpen = vi.fn();
    render(<JournalTradesTable trades={trades} onOpen={onOpen} />);
    const links = screen.getAllByRole("link", { name: /^Journal/ });
    expect(links.map((l) => l.getAttribute("href"))).toEqual([
      "/journal?trade_id=t-win",
      "/journal?trade_id=t-loss",
      "/journal?trade_id=t-open",
    ]);
    expect(links[0]).toHaveClass("min-h-11", "min-w-11");
    fireEvent.click(links[1]!);
    expect(onOpen).toHaveBeenCalledTimes(1);
  });

  it("scrolls horizontally inside its container on narrow screens", () => {
    render(<JournalTradesTable trades={trades} onOpen={() => {}} />);
    expect(screen.getByTestId("data-table").parentElement).toHaveClass("overflow-x-auto");
  });
});

describe("JournalTradesTable real-money badge", () => {
  it("badges live mirror rows only", () => {
    const live: CanonicalJournalTradeListItem = { ...base, id: "t-live", source: "blofin_live_manual", exchange: "BLOFIN_LIVE" };
    render(<JournalTradesTable trades={[base, live]} onOpen={() => {}} />);
    expect(within(screen.getByTestId("data-table-row-t-live")).getByTestId("real-money-badge")).toHaveTextContent("Real money");
    expect(within(screen.getByTestId("data-table-row-t-win")).queryByTestId("real-money-badge")).not.toBeInTheDocument();
    cleanup();
  });
});

describe("liquidation badge", () => {
  afterEach(cleanup);

  it("marks only the rows closed by a liquidation", () => {
    render(
      <JournalTradesTable
        trades={[
          { ...base, id: "t-liq", symbol: "BEATUSDT", exit_reason: "liquidation", net_pnl: "-6000" },
          { ...base, id: "t-full", symbol: "HBARUSDT", exit_reason: "full_margin_loss", net_pnl: "-2000" },
          { ...base, id: "t-ok", symbol: "ETHUSDT", exit_reason: "closed", net_pnl: "-3.25" },
        ]}
        onOpen={vi.fn()}
      />,
    );
    const table = within(screen.getByTestId("data-table"));
    const badges = table.getAllByTestId("liquidated-badge");
    expect(badges).toHaveLength(1);
    expect(badges[0]).toHaveTextContent("Liquidated");
    expect(badges[0].closest("tr")).toHaveTextContent("BEATUSDT");
    const lost = table.getAllByTestId("full-margin-loss-badge");
    expect(lost).toHaveLength(1);
    expect(lost[0]).toHaveTextContent("Lost full margin");
    expect(lost[0].closest("tr")).toHaveTextContent("HBARUSDT");
    expect(lost[0].closest("tr")).not.toContainElement(badges[0]);
  });
});

describe("JournalTradesTable phone cards", () => {
  afterEach(cleanup);

  it("shows one card per trade with coin, side, strategy, P&L, result, date and fees", () => {
    render(<JournalTradesTable trades={trades} onOpen={() => {}} />);
    const cards = within(screen.getByTestId("trade-cards"));
    const win = within(cards.getByTestId("trade-card-t-win"));
    expect(win.getByText("BTCUSDT")).toBeInTheDocument();
    expect(win.getByText("Long")).toBeInTheDocument();
    expect(win.getByText("Nested · Bot")).toBeInTheDocument();
    expect(win.getByText("+12.50")).toHaveClass("text-positive");
    expect(win.getByText("Win")).toBeInTheDocument();
    expect(win.getByText("Fees 0.12")).toBeInTheDocument();
    const loss = within(cards.getByTestId("trade-card-t-loss"));
    expect(loss.getByText("−3.25")).toHaveClass("text-negative");
    expect(loss.getByText("Mine", { exact: false })).toBeInTheDocument();
    expect(within(cards.getByTestId("trade-card-t-open")).getByText("Open")).toBeInTheDocument();
    expect(cards.getByTestId("trade-card-t-open")).toHaveTextContent("No strategy");
    expectNoIdentifiers();
  });

  it("drops the coin and side repeated in a generated strategy name", () => {
    const bot = { ...base, id: "t-bot", strategy_label: "Nested BTCUSDT short 15m 49ae657c4173" };
    render(<JournalTradesTable trades={[bot]} onOpen={() => {}} />);
    expect(within(screen.getByTestId("trade-card-t-bot")).getByText("Nested · 15m · Bot")).toBeInTheDocument();
  });

  it("opens the journal page from the whole card and remembers before navigation", () => {
    const onOpen = vi.fn();
    render(<JournalTradesTable trades={trades} onOpen={onOpen} />);
    const card = screen.getByTestId("trade-card-t-loss");
    expect(card).toHaveAttribute("href", "/journal?trade_id=t-loss");
    fireEvent.click(card);
    expect(onOpen).toHaveBeenCalledTimes(1);
  });

  it("puts cards on phones and the table from md up", () => {
    render(<JournalTradesTable trades={trades} onOpen={() => {}} />);
    expect(screen.getByTestId("trade-cards").parentElement).toHaveClass("md:hidden");
    expect(screen.getByTestId("data-table").parentElement!.parentElement).toHaveClass("hidden", "md:block");
  });

  it("says when there are no trades", () => {
    render(<JournalTradesTable trades={[]} onOpen={() => {}} />);
    expect(screen.getAllByText("No trades yet.")).toHaveLength(2);
  });
});
