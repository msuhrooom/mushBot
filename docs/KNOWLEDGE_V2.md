# Knowledge v2

Knowledge v2 separates approved server knowledge from candidate learning and
personal memory.

## Lifecycle

1. A user asks `!learn <topic>`.
2. The bot searches and summarizes sources.
3. A pending record is written to `knowledge_candidates`.
4. An admin reviews it with `!kb_candidate <candidate_id>`.
5. `!kb_approve <candidate_id>` writes an approved `knowledge_entries` record.
6. Normal chat retrieval reads approved entries only.

Rejected candidates remain in `knowledge_candidates` for audit history.

## Automatic Learning

Passive message learning is controlled by `AUTO_CANDIDATE_LEARNING`. When it is
enabled, the bot silently inspects normal chat messages and may search for a
learnable topic. It never announces automatic learning in the Discord channel.

Automatic learning uses a risk assessment before writing anything:

| Risk | Conditions | Action |
| --- | --- | --- |
| Low | trusted source, high confidence, non-private content | auto-approve into `knowledge_entries` when `AUTO_APPROVE_LOW_RISK=true` |
| Medium | useful summary, but untrusted source or weaker context | write pending `knowledge_candidates` for admin review |
| High | private/personal info, casual emotion/joke, no sources, or uncertain summary | discard and only log locally |

Low-risk auto-approval requires a trusted source whitelist match. LLM confidence
alone is not enough. User-private content is discarded and is not written to
approved knowledge or pending candidates.

## Collections

`knowledge_entries` stores approved knowledge:

- `entry_id`
- `scope`: `guild` or `global`
- `guild_id`
- `domain`: `game`, `slang`, or `general`
- `category`
- `keyword`
- `aliases`
- `content`
- `source_type`
- `sources`
- `confidence`
- `created_by`
- `created_at`
- `updated_at`

`knowledge_candidates` stores pending/reviewed candidate knowledge:

- `candidate_id`
- `guild_id`
- `proposed_domain`
- `proposed_category`
- `keyword`
- `aliases`
- `summary`
- `sources`
- `origin_message`
- `requested_by`
- `confidence`
- `status`: `pending`, `approved`, or `rejected`
- `risk_level`: `low`, `medium`, or `high`
- `risk_reasons`
- `trusted_sources`
- `privacy_flags`
- `auto_action`: `approve`, `pending`, or `discard`
- `assessed_at`
- `reviewed_by`
- `reviewed_at`
- `created_at`

## Legacy Data

The old `game_knowledge` and `internet_slang` collections are not migrated,
read, modified, or deleted by Knowledge v2. They remain available for manual
recovery/export if needed.

## Commands

Existing command names are preserved:

- `!knowledge <keyword>` searches approved v2 entries.
- `!learn <topic>` creates a pending candidate.
- `!kb_add_game` and `!kb_add_slang` create approved manual entries.
- `!kb_search_game` and `!kb_search_slang` search approved v2 entries.
- `!kb_stats` reports v2 entries and candidates only.

Candidate review commands:

- `!kb_candidates [pending|all] [limit]`
- `!kb_candidate <candidate_id>`
- `!kb_approve <candidate_id>`
- `!kb_reject <candidate_id> <reason>`

`!kb_clear_server CONFIRM` deletes this server's v2 entries and candidates only.
It does not delete user memories or legacy knowledge collections.

## Configuration

- `AUTO_CANDIDATE_LEARNING=false` keeps passive per-message learning disabled.
  Set it to `true` to allow silent risk-assessed background learning.
- `AUTO_APPROVE_LOW_RISK=true` allows low-risk automatic approval.
- `KNOWLEDGE_TRUSTED_DOMAINS=zh.moegirl.org.cn,wiki.biligame.com,fandom.com,wikipedia.org,bilibili.com/read`
  controls the domain/path whitelist required for low-risk approval.
- `KNOWLEDGE_MIN_AUTO_APPROVE_CONFIDENCE=0.85` controls the minimum risk
  confidence needed for low-risk approval.
- `DEEPSEEK_MODEL=deepseek-chat` controls the default model used by the shared
  LLM client.
- `KNOWLEDGE_SEARCH_PROVIDER=default` is reserved for future provider selection.
