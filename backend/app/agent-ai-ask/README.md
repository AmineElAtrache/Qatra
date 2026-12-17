# Ask Qatra

## Guide de développement

Le paquet fournit le routage partagé et le client en ligne de commande.
Le serveur FastAPI vérifie les droits et charge les résultats de la parcelle.
Le client ne reçoit jamais les clés des fournisseurs de modèles.

| Besoin | Fichier à ouvrir |
| --- | --- |
| Ajouter une intention | [core/models.py](src/agent_ai_ask/core/models.py) et [core/routing.py](src/agent_ai_ask/core/routing.py) |
| Reconnaître une langue ou une salutation | [core/routing.py](src/agent_ai_ask/core/routing.py) |
| Modifier les salutations et les présentations | [core/messages.py](src/agent_ai_ask/core/messages.py) |
| Gérer l’historique local du CLI | [core/memory.py](src/agent_ai_ask/core/memory.py) |
| Modifier les commandes interactives et par lot | [client/cli.py](src/agent_ai_ask/client/cli.py) et [client/orchestrator.py](src/agent_ai_ask/client/orchestrator.py) |
| Modifier les appels HTTP, les reprises et le parallélisme | [client/execution.py](src/agent_ai_ask/client/execution.py) |
| Changer la route ou les droits | [api/v1/ask.py](../api/v1/ask.py) |
| Gérer les relances comme « Pourquoi ? » | [services/ask/orchestrator.py](../services/ask/orchestrator.py) |
| Choisir le traitement d’une question | [services/explain.py](../services/explain.py) |
| Modifier les réponses locales | [services/ask/templates.py](../services/ask/templates.py) et [services/grounding.py](../services/grounding.py) |
| Intégrer un modèle ou vérifier ses réponses | [services/ask/providers.py](../services/ask/providers.py) |

### Ajouter un sujet

1. Déclarer une valeur dans `Intent`, puis ses mots-clés dans `INTENT_KEYWORDS`
   et son ordre de priorité dans `_PRIORITY`. Tester les ambiguïtés avec les sujets existants.
2. Dans `ask_qatra`, sélectionner une réponse traduite dans les quatre langues.
   Prévoir une réponse si la valeur enregistrée est absente ou invalide.
3. Ajouter un test de routage dans `tests/`, un test de réponse dans
   `backend/tests/` et un cas avec des données manquantes. Le contrat HTTP
   doit conserver `answer.answer`, `answer.language`, `answer.source`,
   `answer.note`, les quatre traductions et `from_recommendation_id`.

### Mémoire et confidentialité

La migration `0005_ask_turns` ajoute une table privée par agriculteur et parcelle.
Elle conserve les questions, les réponses multilingues, le sujet et la langue
jusqu’à la suppression de la discussion, y compris après un redémarrage.
Le client web recharge les échanges avec `GET /api/v1/plots/{public_id}/ask/history`.
Le nom vient de la dernière présentation explicite dans la discussion.
Pour la conversation et les explications d’irrigation, le fournisseur configuré
peut recevoir les 12 derniers échanges, limités à 600 caractères par message.
[dialogue.py](../services/ask/dialogue.py) remplace le nom reconnu par `[NAME]`
et les réponses agronomiques par leur sujet. Le texte libre peut contenir
des informations personnelles. Le rappel local dans [memory.py](../services/ask/memory.py)
reste disponible en cas d’échec du modèle. Les relances utilisent les résultats actuels.
Le mode lot utilise `use_context=false` et ne lit ni ne modifie cette mémoire.
Le bouton **Nouvelle discussion** et la commande interactive `clear` appellent
`POST /api/v1/plots/{public_id}/ask/clear` sans supprimer les recommandations.

### Installation depuis le dossier backend

```powershell
python -m pip install -r requirements.txt -e ./app/agent-ai-ask
python -m pytest -q
python -m agent_ai_ask --help
```

Docker installe le paquet en mode modifiable. Les tests du client utilisent
le module pytest d’AnyIO fourni avec les dépendances HTTP.

## What this directory contains

This directory is an installable command-line client for the existing Ask
Qatra API. It does not duplicate assistant logic or call Gemini, Grok or
Ollama directly. The running backend remains responsible for authorization,
plot data, provider selection, answer grounding and fallbacks:

- HTTP route and plot ownership check: [`../api/v1/ask.py`](../api/v1/ask.py)
- Shared Ask service and [provider adapters](../services/ask/providers.py)
- Provider and application settings: [`../core/config.py`](../core/config.py)
- Farmer chat UI: [`../../../web/src/app/ask/page.tsx`](../../../web/src/app/ask/page.tsx)

Ask Qatra uses the configured model to interpret conversation history and
draft responses. The recommendation engine supplies the facts. Ask never
runs a new irrigation calculation.

## CLI client

Install the package from this directory:

```powershell
python -m pip install -e .
```

Set the API URL, a farmer access token and the public plot ID in the process
environment. The token can be obtained from the normal Qatra login flow; it is
never printed by the CLI.

```powershell
$env:QATRA_API_URL = "http://localhost:8000"
$env:QATRA_ACCESS_TOKEN = "<farmer-access-token>"
$env:QATRA_PLOT_ID = "MA-001"
agent-ai-ask --language en "How much water today?"
```

The same values can be passed explicitly with `--api-url`, `--token` and
`--plot-id`. `--language` accepts `en`, `fr`, `ar` or `darija`; omit it to let
the backend detect the question language. Use `agent-ai-ask --help` to see all
options.

The client sends one authenticated `POST /api/v1/plots/{public_id}/ask`
request and prints the selected-language answer. It does not persist chat
history or plot data. If the API reports an LLM fallback, the CLI prints the
grounded answer to standard output and a short warning to standard error.

## Main web request flow

```mermaid
sequenceDiagram
    actor Farmer
    participant UI as Ask Qatra page
    participant API as FastAPI ask route
    participant DB as PostgreSQL
    participant Ask as ask_qatra service
    participant LLM as Gemini, Grok, or Ollama

    Farmer->>UI: Select plot and ask question
    UI->>API: POST /api/v1/plots/{public_id}/ask
    API->>API: Authenticate farmer and verify plot ownership
    API->>DB: Load latest recommendation and satellite analysis
    DB-->>API: Saved plot evidence
    API->>Ask: Question, language, plot-specific evidence
    Ask->>Ask: Detect language and classify intent
    alt Greeting or general conversation
        Ask->>LLM: Question and recent dialogue, with plot replies reduced to topics
        LLM-->>Ask: Multilingual chat or topic lookup
    else Eligible irrigation explanation
        Ask->>LLM: Question, recent dialogue and allowed placeholders
        LLM-->>Ask: Draft containing those placeholders
        Ask->>Ask: Validate draft and insert saved values locally
    else Other plot question
        Ask->>Ask: Build localized answer from stored evidence
    end
    Ask-->>API: Localized answer, selected source, and note
    API-->>UI: Answer and latest recommendation ID
    UI-->>Farmer: Render selected language and other-language options
```

The route queries only a plot owned by the authenticated farmer. It uses the
latest recommendation row and the plot's current satellite-analysis report.
When the route has no recommendation, it passes an explicit empty state to
Ask; it does not silently use another plot's snapshot.

## Intent and language handling

`ask_qatra` handles introductions locally, detects standalone greetings,
selects English, French, Arabic or Latin-script Darija, and classifies
substantive questions. Current intents include satellite, missing data,
disease risk, spraying, irrigation, summary and general conversation.

Satellite, missing-data and spray questions use deterministic localized
templates. Summary questions combine the saved recommendation, risk and spray
status. Irrigation questions use a template unless a validated dose and all
required inputs are available. The FAO and INRA references contribute only
qualitative summaries.

The web page sends one question at a time; it does not send its visible chat
history to the backend. The API response contains all four localized texts,
the selected `language`, the selected `answer`, a `source`, and a `note`.
`from_recommendation_id` identifies the saved recommendation used by the
web route.

## LLM boundary and grounding

`LLM_config` selects `gemini`, `grok` or `local` (Ollama). The corresponding
credentials and model settings are read from application settings:

- Gemini: `API_KEY_gemini` and `GEMINI_MODEL`
- Grok: `GROK_API` and `GROK_MODEL`
- Ollama: `OLLAMA_BASE_URL` and `OLLAMA_MODEL`

The model is not given authority to create agronomic facts:

- A contextual chat response must pass checks in all four languages. A lookup
  selects a supported topic. The backend ignores any model-supplied lookup values.
- For an eligible irrigation explanation, the model receives permitted
  placeholders such as `[DOSE]` and `[ETC]`. The saved values stay on the server.
- The backend rejects drafts with missing, duplicated or unknown placeholders
  and rejects generated numbers or units. It then substitutes saved values
  and localized labels itself.
- A validation hold suppresses the dose. Spray restrictions are kept separate
  from irrigation model prompts and remain determined by the saved result.
- Satellite changes are described from stored comparison fields; Ask does not
  calculate a difference, infer crop stress or invent missing observations.

The source identifies the final answer renderer. A model-routed satellite
lookup returns a template because the server renders the stored readings.

## Provider failures and fallbacks

Missing credentials, unsupported provider selection, provider HTTP/network
errors, malformed responses, rejected model output or a non-usable response
fall back to the local answer. The response `source` is `template` when no
model is needed, the provider name when a draft is accepted, or `fallback`
when a configured provider did not produce usable output.

Provider failures are logged by the backend. The web Ask page logs a browser
console warning when `source` is `fallback`; it still renders the local
grounded answer and does not display provider error details to the farmer.

## Messaging channels

Telegram and WhatsApp webhooks call the same `ask_qatra` service. They do not
currently identify a sender's plot in the Ask request; when no explicit plot
payload is supplied, the service can use the shared offline snapshot at
`backend/artifacts/last_stored_state.json`. That prototype snapshot is not a
per-sender conversation store.

## Tests

From the `backend` directory, run:

```powershell
python -m pytest -q tests/test_ask_qatra.py tests/test_explanation_grounding.py tests/test_backend_access.py
```

These tests cover intent handling, language selection, ownership, stored-data
grounding, provider adapters, fallback behavior and protection against
invented measurements.

Run the standalone client tests from this directory with:

```powershell
$env:PYTHONPATH = "src"
python -m pytest -q tests
```


The interactive CLI handles standalone greetings and introductions locally.
For the web route, a greeting can use the configured provider. The CLI keeps
its own bounded local transcript and sends only the current question.
