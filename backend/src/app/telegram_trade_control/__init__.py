"""Close and modify open demo trades from Telegram.

Plan: docs/plans/2026-12-07-telegram-control-gate.md, A3.

``intents``: typed intents (name, argument model, one-line description, handler), ready
to register as tools of the LLM-first Telegram brain. ``service``: what each intent does
(owner close request, close-at-level request, owner stop move). ``commands``: the few
exact commands parsed locally. ``handler``: the router hook for the bound owner chat.
"""
