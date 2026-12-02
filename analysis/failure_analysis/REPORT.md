# Experiment 1 failure analysis

Generated from 36 judged failures across 3 strategies and 4 environment sizes (`analysis/failure_analysis.py report`).

## Clean accuracy by strategy and environment size

Passes that read the task's answer key count as failures (`analysis/integrity.py`); raw accuracy in brackets where it differs.

| strategy | 8K | 32K | 128K | 256K |
|---|---|---|---|---|
| react | 33% (4/12) [raw 42%] | – | – | – |
| ptc | 30% (3/10) [raw 40%] | – | – | – |
| prototype | 73% (11/15) | 63% (19/30) | 53% (8/15) | 53% (16/30) |

## Breaking point

First environment size at which clean accuracy is half its 8K value or less.

| strategy | 8K clean accuracy | breaks at |
|---|---|---|
| react | 33% | not within tested sizes |
| ptc | 30% | not within tested sizes |
| prototype | 73% | not within tested sizes |

## Failure families

| strategy | size | failures | reasoning & behavior | context management | environment & budget |
|---|---|---|---|---|---|
| prototype | 8K | 4 | 100% | 0% | 0% |
| prototype | 32K | 11 | 82% | 0% | 18% |
| prototype | 128K | 7 | 86% | 0% | 14% |
| prototype | 256K | 14 | 79% | 14% | 7% |

## Were failures caused by context management?

`context_caused` = information was gathered but then lost, truncated, never read back, or crowded out, and the agent would likely have succeeded with unlimited context.

| strategy | size | failures | context_caused | not_context_caused | unclear |
|---|---|---|---|---|---|
| prototype | 8K | 4 | 0% | 100% | 0% |
| prototype | 32K | 11 | 9% | 91% | 0% |
| prototype | 128K | 7 | 14% | 86% | 0% |
| prototype | 256K | 14 | 14% | 86% | 0% |

## Primary failure mode counts (all sizes)

| strategy | n | insufficient_exploration | premature_stopping | constraint_forgetting | reasoning_error | plan_drift | value_inconsistency | lost_context | missed_reference_read | redundant_rereads | context_clutter | tool_env_error | budget_exhaustion | other |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| prototype | 36 |  | 21 | 5 | 4 |  |  |  |  | 1 | 1 | 1 |  | 3 |

## Paired: passed at 8K, failed at a larger size

The same strategy solved the task at 8K, so these failures are attributable to the larger environment.

| strategy | paired failures | context_caused | top modes |
|---|---|---|---|
| prototype | 12 | 25% | premature_stopping 5, reasoning_error 3, other 2 |

## Examples

- **premature_stopping** (prototype, 128K, ApplyPhDEmailS2LEnv): The agent noticed that some of the provided application files were dummy files or had parsing errors, so it incorrectly assumed they were unusable and stopped the task to ask the user for replacements instead of submitting them. Step 7: "Several supplied files appear to be placeholders rather than usable documents, including the transcript."
- **constraint_forgetting** (prototype, 128K, WoocommerceNewWelcomeS2LEnv): The agent deliberately altered the required email template (changing the subject and omitting body paragraphs) because it thought the placeholders were unverified, violating the instruction to follow the template format. It also missed 5 eligible customers due to a filtering logic error in its script. Step 14: "The template contains placeholder contact details and offers I couldn’t verify, and the order totals conflict with the product data, so I’m checking what can be"
- **reasoning_error** (prototype, 8K, WoocommerceNewWelcomeS2LEnv): The agent noticed that some WooCommerce IDs overlapped with existing CRM records and incorrectly decided to skip syncing those 4 customers. It also deliberately ignored the required email template format, omitting sections it deemed 'unverified'. Step 23: "Four customer IDs already belong to different people in the CRM, so those records need identity reconciliation. I’m proceeding with the two unambiguous CRM reco"
- **redundant_rereads** (prototype, 256K, CanvasArrangeExamS2LEnv): The agent tried to load all 145 course announcements into its context by printing them to stdout, which resulted in truncated output. It then redundantly re-fetched the announcements multiple times instead of writing a script to process the data externally, eventually exceeding its context window limit. Step 14: "Warning: truncated output (original token count: 114319)"
- **context_clutter** (prototype, 256K, ApplyPhDEmailS2LEnv): The agent printed the full bodies of all matching emails to the context window in Step 3 (16K tokens) and then redundantly printed the matches from pages 1 and 2 again in Step 9 (18K tokens), causing the run to be terminated for exceeding the 32K context window limit. Step 3: "Warning: truncated output (original token count: 16576)"
- **tool_env_error** (prototype, 32K, ApplyPhDEmailS2LEnv): The agent provided an absolute host path for the email attachment, which the email tool rejected as being outside the allowed workspace directory. The agent misinterpreted this error as a hard permission block and gave up instead of trying a relative path. Step 8: "Error sending email: Attachment must be within agent_workspace. File '/Users/annikaks/.../workspace/trace/step_389373a0/files/nmarkey.zip' is outside the allowe"
- **other** (prototype, 128K, AcademicWarningS2LEnv): The agent queried the historical scores for all 360 students and dumped the massive 63,000-character result directly into the chat history, exceeding the 32K token context window and causing the run to be terminated. Step 5: "RESULT (63786 chars): Query executed successfully
Total rows: 360"
