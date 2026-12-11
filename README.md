# NEXORA AI (Telegram bot, Gemini)

Single-file Telegram bot powered by Gemini (`gemini-3.5-flash-lite`).

## Features
- Chat with Gemini, conversation context kept per chat (last 12 turns).
- Voice messages -> transcribed/understood by Gemini -> text answer.
- Images -> Gemini vision.
- PDF documents -> Gemini reads, summarises, answers about them.
- `/clear` wipes the conversation, `/settings` picks reply style (مختصر / مفصل).
- Commands: /start /help /clear /about /settings (registered with `setMyCommands` at startup).

## Env vars
| var | value |
|---|---|
| `BOT_TOKEN` | token from BotFather |
| `GEMINI_API_KEY` | Google AI Studio key (stored in the vault) |
| `GEMINI_MODEL` | `gemini-3.5-flash-lite` (default) |
| `MAX_HISTORY_TURNS` | optional, default 12 |
| `PORT` | set by the host; serves `/` health text for keep-alive pings |

## Smart Mode (Business bot)
The bot can also work as a Telegram **Business** bot (Secretary Mode): it reads the
incoming messages of a connected account, drafts a reply with Gemini, and either
sends it after the owner approves it or sends it automatically, depending on the
owner's settings. Nothing about the owner's account is stored - no session, no
password, no `api_id`: the owner connects the bot from Telegram itself.

Full design, commands and setup steps: [SMART_MODE.md](SMART_MODE.md).

## Run locally
```
pip install -r requirements.txt
BOT_TOKEN=... GEMINI_API_KEY=... python bot.py
```

## Deploy on Render (free)
1. Push this folder to a GitHub repo.
2. Render -> New -> Web Service -> connect the repo.
3. Build: `pip install -r requirements.txt` / Start: `python bot.py`.
4. Add env vars `BOT_TOKEN`, `GEMINI_API_KEY` (secret), `GEMINI_MODEL`.
5. Keep-alive: point cron-job.org at the service URL every 5 min (free tier sleeps).
