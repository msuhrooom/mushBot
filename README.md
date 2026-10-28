# MushBot

MushBot is a modular Discord assistant that combines conversational AI,
long-term knowledge and memory, follow-up tasks, media features, and rhythm
game integrations. The project is built in Python with Pycord and separates
Discord commands, agent orchestration, prompts, services, and persistence so
that individual features can be developed and tested independently.

## Highlights

- Agent runtime with planning, tool routing, trace support, and safe fallbacks.
- Context-aware replies backed by knowledge search and persistent memory.
- Follow-up and heartbeat services for asynchronous tasks.
- Optional MongoDB persistence with local repository fallbacks.
- Voice, media, maimai, and ONGEKI integrations.
- Unit tests covering the agent, context builder, knowledge, memory, mood,
  prompts, and service layers.

## Project structure

```text
src/
  chat/       agent, context, knowledge, prompts, and reply pipeline
  cogs/       Discord command and event integrations
  services/   application services and external integrations
  manager/    asynchronous task management
tests/        unit and integration-style tests
docs/         design and feature documentation
```

## Local setup

Python 3.10 or newer is recommended.

```bash
python -m venv .venv
source .venv/bin/activate
pip install -r src/requirements.txt
cp .env.example .env
```

Add a Discord bot token to `.env`, then run:

```bash
python src/bot.py
```

Optional integrations use the environment variables documented in
`.env.example`. Runtime session data, logs, downloaded speech models, and
credentials are deliberately excluded from this repository.

## Tests

```bash
pip install pytest pytest-asyncio
pytest -q
```

## Privacy note

This public repository is a clean source snapshot. It does not contain bot
conversation history, user sessions, production logs, credentials, or private
deployment configuration.
