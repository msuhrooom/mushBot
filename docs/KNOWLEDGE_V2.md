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

## Guild Lore

Guild lore is stored as server-scoped Knowledge v2 data, not personal memory.
Approved lore entries use `domain=general`, `category=lore`, `scope=guild`, and
`source_type=manual_lore` or `approved_lore_candidate`.

Lore commands:

- `!lore <keyword>` searches approved lore in the current server.
- `!lore_suggest <keyword> | <解释>` creates a pending lore candidate.
- `!lore_add <keyword> | <解释>` adds approved lore directly. Admin only.
- `!lore_alias <keyword> | <alias1,alias2>` adds aliases. Admin only.
- `!lore_delete <keyword>` deletes approved guild lore. Admin only.
- `!lore_candidates [limit]` lists pending lore candidates. Admin only.
- `!lore_clear_candidates CONFIRM` deletes pending lore candidates in the current
  server. It does not delete approved lore or reviewed candidate history.
- `!lore_scan [days=7] [per_channel_limit=1000]` scans recent history across
  readable text channels in the server and creates pending lore candidates from
  repeated safe phrases. Admin only.
- `!lore_approve <candidate_id>` approves a lore candidate. Admin only.
- `!lore_approve <candidate_id> | <正式解释>` approves a lore candidate while
  replacing the scanned/suggested summary with the final meaning.
- `!lore_reject <candidate_id> <reason>` rejects a lore candidate. Admin only.

Approved lore is retrieved during normal chat through `KnowledgeService`. Pending
lore candidates are not used in replies. Lore is never made global by lore
commands.

`!lore_scan` does not use web search and does not auto-approve anything. It scans
readable server text channels, skips bot messages, commands, obvious private
information, pure reactions, and common chat fragments such as "你觉得" or
"怎么样". Scan candidates should be treated as hints; admins should approve them
with a final meaning instead of accepting the scan summary blindly.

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
- `LORE_PASSIVE_SUGGEST_ENABLED=false` keeps passive lore candidate detection
  disabled. v1 lore should normally be added or suggested through commands.
- `LORE_MIN_REPEAT_COUNT=3` is reserved for passive repeated-phrase detection.
- `LORE_REPEAT_WINDOW_MESSAGES=200` is reserved for passive repeated-phrase
  detection.
