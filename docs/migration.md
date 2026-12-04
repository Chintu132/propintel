# Migration to the CP1 revision

The local search covered Desktop, Downloads, Documents/Codex, available AI portfolio folders, Git checkout names and remotes, and ZIP contents. The revised CP1 package and two earlier portfolio ZIPs contain planning documents for PropIntel. The original executable MVP was not located. The planning archives were left in place.

CP1 explicitly starts a separate repository and replaces the old SQLite assistant. PI01 reuses the approved business scope and data rules from CP1. Carry forward the property operations concepts, the four KPI definitions, the explicit reporting dates and grain, and the requirement to cite SQL results. The old SQLite schema, static assistant, policy and recommendation workflow, RAG, and MCP are outside the revision. There is no source or historical regression parity claim. The approved CP1 acceptance criteria remain the baseline.

Postgres owns the new data boundary. A reader has access only to the analytics schema and to objects explicitly granted there. The trace writer can select and append trace records only. It has no access to analytics. The application uses neither the database administrator nor a model provider. The database binds to local loopback for development. Compose initializes the schema and roles on a fresh project volume.

Trace rows use a transaction-local session ID. The future application must derive that ID from its trusted session mechanism and set it at the start of each trace transaction. A writer connection can set that ID, so protect its credential and avoid exposing arbitrary SQL to clients. The database administrator is a separate trusted role used for initialization and test setup.

CP2 and CP3 require a manual independent review of the tested candidate and a separate owner approval. The older CP1 checklist's reference to Claude is superseded by the owner's manual-review decision. A builder or review finding cannot grant owner approval.
