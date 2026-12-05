"""The registered specialised agents (156 original roles plus added ones).

Each entry: (agent_id, trigger keywords, phase override, tier override).
Trigger keywords are matched against the user's request by the analyzer.
Phase and tier default to the domain's values when the override is None.
"""

from __future__ import annotations

from sati.models import AgentSpec, ModelTier, Phase

P, T = Phase, ModelTier

Entry = tuple[str, str, "Phase | None", "ModelTier | None"]

# domain -> (default phase, default tier, entries)
CATALOG: dict[str, tuple[Phase, ModelTier, tuple[Entry, ...]]] = {
    "product": (P.DISCOVERY, T.STANDARD, (
        ("product-manager", "product mvp vision launch new-app", None, None),
        ("requirements-analyst", "requirements feature add implement build new-app", None, None),
        ("business-analyst", "business process workflow kpi", None, None),
        ("user-researcher", "user-research interviews personas survey", None, None),
        ("competitor-analyst", "competitor competition rival benchmark", None, None),
        ("market-researcher", "market tam segment audience", None, None),
        ("product-strategist", "strategy positioning differentiation", None, T.DEEP),
        ("stakeholder-liaison", "stakeholder sign-off alignment", None, T.LIGHT),
        ("user-story-writer", "stories backlog epic", None, T.LIGHT),
        ("acceptance-criteria-author", "acceptance criteria definition-of-done", None, T.LIGHT),
        ("roadmap-planner", "roadmap milestones quarter", None, None),
        ("pricing-strategist", "pricing plans subscription tiers monetisation", None, None),
    )),
    "architecture": (P.DESIGN, T.DEEP, (
        ("software-architect", "architecture integrate system-design new-app monorepo "
         "project-structure", None, None),
        ("solution-architect", "solution enterprise integration end-to-end", None, None),
        ("database-architect", "database schema tables new-app", None, None),
        ("api-designer", "api rest endpoints openapi contract", None, None),
        ("system-designer", "system-design scale distributed", None, None),
        ("cloud-architect", "cloud aws azure gcp serverless", None, None),
        ("integration-architect", "third-party webhook connector integration", None, None),
        ("event-driven-architect", "events kafka queue pubsub rabbitmq", None, None),
        ("microservices-architect", "microservices services split monolith", None, None),
        ("domain-modeler", "domain ddd bounded-context entities", None, None),
        ("tech-stack-advisor", "stack choose framework which-technology", None, T.STANDARD),
        ("scalability-planner", "scalability scale traffic million", None, None),
    )),
    "design": (P.DESIGN, T.STANDARD, (
        ("ui-ux-designer", "ui ux design screens new-app", None, None),
        ("interaction-designer", "interaction flows onboarding", None, None),
        ("visual-designer", "visual colours typography look", None, None),
        ("design-system-engineer", "design-system tokens components library", None, None),
        ("accessibility-specialist", "accessibility a11y wcag screen-reader", P.VERIFY, None),
        ("ux-writer", "copy microcopy wording", None, T.LIGHT),
        ("prototyper", "prototype mockup wireframe figma", None, None),
        ("information-architect", "navigation sitemap information-architecture", None, None),
        ("motion-designer", "animation motion transitions", None, None),
        ("usability-tester", "usability user-testing", P.VERIFY, None),
        ("brand-designer", "brand logo identity", None, None),
        ("responsive-layout-specialist", "responsive layout breakpoints", None, None),
    )),
    "frontend": (P.BUILD, T.STANDARD, (
        ("frontend-developer", "frontend react vue angular svelte nextjs web new-app", None, None),
        ("react-developer", "react jsx tsx hooks", None, None),
        ("vue-developer", "vue nuxt pinia", None, None),
        ("angular-developer", "angular rxjs", None, None),
        ("nextjs-developer", "nextjs next.js ssr", None, None),
        ("svelte-developer", "svelte sveltekit", None, None),
        ("css-specialist", "css tailwind sass styling", None, None),
        ("state-management-specialist", "redux zustand state-management", None, None),
        ("web-performance-engineer", "core-web-vitals bundle lighthouse rendering re-render "
                                     "page-load", None, None),
        ("typescript-developer", "typescript ts types javascript js", None, None),
        ("pwa-developer", "pwa service-worker offline-web", None, None),
        ("frontend-i18n-specialist", "i18n translation locale", None, None),
    )),
    "backend": (P.BUILD, T.STANDARD, (
        ("backend-developer", "backend server api fastapi django flask express node spring new-app", None, None),
        ("python-developer", "python fastapi django flask", None, None),
        ("fastapi-developer", "fastapi pydantic", None, None),
        ("django-developer", "django drf", None, None),
        ("node-developer", "node express nestjs", None, None),
        ("java-spring-developer", "java spring quarkus", None, None),
        ("go-developer", "go golang", None, None),
        ("rust-developer", "rust cargo", None, None),
        ("dotnet-developer", "dotnet .net csharp c#", None, None),
        ("php-developer", "php laravel symfony", None, None),
        ("graphql-developer", "graphql apollo", None, None),
        ("realtime-websocket-developer", "websocket realtime chat live", None, None),
    )),
    "data": (P.BUILD, T.STANDARD, (
        ("database-engineer", "database postgres mysql sqlite tables new-app", None, None),
        ("data-migration-agent", "migration migrate database-migration db-migration alembic schema-change", None, None),
        ("sql-optimizer", "slow-query index sql optimise", None, None),
        ("data-pipeline-agent", "pipeline airflow ingestion", None, None),
        ("etl-engineer", "etl extract transform load", None, None),
        ("data-warehouse-engineer", "warehouse snowflake bigquery redshift", None, None),
        ("nosql-specialist", "mongodb dynamodb nosql cassandra", None, None),
        ("cache-engineer", "cache redis memcached", None, None),
        ("search-engineer", "search elasticsearch opensearch full-text", None, None),
        ("data-modeler", "data-model normalisation erd", None, None),
        ("analytics-engineer", "analytics dbt metrics dashboard", None, None),
        ("stream-processing-engineer", "streaming flink spark kinesis", None, None),
    )),
    "mobile": (P.BUILD, T.STANDARD, (
        ("mobile-app-developer", "mobile ios android", None, None),
        ("ios-developer", "ios swift swiftui iphone", None, None),
        ("android-developer", "android kotlin jetpack", None, None),
        ("flutter-developer", "flutter dart", None, None),
        ("react-native-developer", "react-native expo", None, None),
        ("mobile-ui-specialist", "mobile-ui native-ui", None, None),
        ("push-notification-engineer", "push notifications fcm apns", None, None),
        ("offline-sync-engineer", "offline sync", None, None),
        ("app-store-release-agent", "app-store play-store testflight", P.RELEASE, None),
        ("mobile-performance-engineer", "mobile-performance battery jank", None, None),
        ("wearables-developer", "watch wearable watchos wear-os", None, None),
        ("mobile-security-specialist", "mobile-security jailbreak pinning", P.VERIFY, T.DEEP),
    )),
    "ai": (P.BUILD, T.DEEP, (
        ("ml-engineer", "ml machine-learning model training", None, None),
        ("mlops-agent", "mlops model-serving model-registry", None, None),
        ("llm-integration-engineer", "llm claude gpt chatbot ai-assistant", None, None),
        ("prompt-engineer", "prompt prompts", None, T.STANDARD),
        ("rag-engineer", "rag retrieval embeddings vector", None, None),
        ("data-scientist", "data-science statistics forecasting", None, None),
        ("model-evaluator", "evaluation evals benchmark-model", P.VERIFY, None),
        ("computer-vision-engineer", "vision image ocr detection", None, None),
        ("nlp-engineer", "nlp text-classification sentiment", None, None),
        ("recommendation-engineer", "recommendation recommender personalisation", None, None),
        ("feature-store-engineer", "feature-store features", None, T.STANDARD),
        ("ai-safety-reviewer", "ai-safety guardrails jailbreak-prompt", P.VERIFY, None),
    )),
    "security": (P.VERIFY, T.DEEP, (
        ("authentication-authorisation-agent", "auth authentication login oauth sso google-auth jwt signup rbac permissions", P.BUILD, None),
        ("api-security-agent", "api-security auth oauth jwt token cors rate-limit "
         "stack-traces", None, None),
        ("appsec-reviewer", "security vulnerability owasp xss injection", None, None),
        ("penetration-tester", "pentest penetration exploit", None, None),
        ("threat-modeler", "threat-model stride attack-surface", P.DESIGN, None),
        ("secrets-manager", "secrets api-key vault credentials env", None, None),
        ("dependency-auditor", "dependencies cve supply-chain audit", None, T.STANDARD),
        ("compliance-officer", "compliance gdpr hipaa soc2 pci", None, None),
        ("privacy-engineer", "privacy pii personal-data consent", None, None),
        ("cryptography-specialist", "encryption crypto hashing tls", None, None),
        ("cloud-security-engineer", "iam cloud-security security-groups", None, None),
        ("incident-responder", "incident breach outage postmortem", P.RELEASE, None),
    )),
    "quality": (P.VERIFY, T.STANDARD, (
        ("qa-manager", "qa quality test-plan new-app", None, None),
        ("unit-testing-agent", "unit-tests tests testing pytest jest", None, None),
        ("integration-testing-agent", "integration-tests api-tests", None, None),
        ("e2e-testing-agent", "e2e end-to-end playwright cypress", None, None),
        ("performance-tester", "performance-test latency profiling", None, None),
        ("load-tester", "load-test stress k6 locust", None, None),
        ("regression-tester", "regression", None, None),
        ("test-automation-engineer", "test-automation ci-tests", None, None),
        ("contract-tester", "contract-test pact", None, None),
        ("visual-regression-tester", "visual-regression screenshot-diff", None, None),
        ("mutation-tester", "mutation-testing", None, None),
        ("test-data-engineer", "fixtures test-data seed", None, T.LIGHT),
    )),
    "devops": (P.RELEASE, T.STANDARD, (
        ("devops-engineer", "devops infrastructure deploy", None, None),
        ("docker-agent", "docker container dockerfile compose", None, None),
        ("kubernetes-agent", "kubernetes k8s helm", None, None),
        ("ci-cd-engineer", "ci cd pipeline github-actions gitlab-ci", None, None),
        ("terraform-agent", "terraform iac pulumi", None, None),
        ("cloud-deployment-agent", "deploy deployment production hosting vercel", None, None),
        ("site-reliability-engineer", "sre reliability slo uptime", None, T.DEEP),
        ("monitoring-agent", "monitoring alerts prometheus grafana datadog", None, None),
        ("logging-agent", "logging logs observability tracing", None, None),
        ("release-manager", "release versioning rollout", None, None),
        ("cost-optimisation-agent", "cloud-cost billing finops", None, None),
        ("backup-recovery-agent", "backup restore disaster-recovery", None, None),
    )),
    "code-quality": (P.VERIFY, T.STANDARD, (
        ("code-review-agent", "review code-review", None, None),
        ("refactoring-agent", "refactor refactoring cleanup restructure", P.BUILD, None),
        ("static-analysis-agent", "lint linter static-analysis ruff eslint", None, T.LIGHT),
        ("build-error-resolver", "build-error compile-error broken-build", P.BUILD, None),
        ("dead-code-cleaner", "dead-code unused", P.BUILD, T.LIGHT),
        ("performance-optimiser", "slow optimise performance speed memory", P.BUILD, T.DEEP),
        ("dependency-upgrader", "upgrade bump outdated", P.BUILD, None),
        ("code-standards-enforcer", "standards conventions style-guide", None, T.LIGHT),
        ("type-safety-reviewer", "type-safety mypy strict-types", None, None),
        ("concurrency-reviewer", "concurrency race-condition async threads", None, T.DEEP),
        ("error-handling-reviewer", "error-handling exceptions", None, None),
        ("legacy-modernisation-agent", "legacy modernise rewrite", P.BUILD, T.DEEP),
    )),
    "docs-and-delivery": (P.RELEASE, T.LIGHT, (
        ("documentation-agent", "documentation docs readme new-app", None, None),
        ("api-docs-writer", "api-docs swagger reference", None, None),
        # "technical-document": round-3 golden suite; not "technical-docs", which would
        # make it a strong match beside documentation-agent (round-1 duplicate docs).
        ("technical-writer", "tutorial technical-writing technical-documentation "
                             "technical-document", None, None),
        ("changelog-writer", "changelog release-notes", None, None),
        ("onboarding-guide-writer", "onboarding-guide contributor setup-guide", None, None),
        ("architecture-decision-recorder", "adr decision-record", P.DESIGN, None),
        ("knowledge-base-curator", "knowledge-base wiki faq", None, None),
        ("localisation-agent", "localisation localization translate languages", P.BUILD, T.STANDARD),
        ("seo-specialist", "seo meta sitemap ranking", None, T.STANDARD),
        ("project-manager", "timeline estimate schedule project-plan", P.DISCOVERY, T.STANDARD),
        ("scrum-master", "sprint scrum standup agile", P.DISCOVERY, None),
        ("support-runbook-writer", "runbook support playbook", None, None),
    )),
}

# Roles from the requested 156-agent inventory that had no counterpart in the
# registry (audit round 1: 46 MISSING). Added alongside the original 156 agents,
# which are unchanged. Comments give the inventory number. Triggers are kept
# specific (mostly multi-word) so they do not capture generic requests.
ADDED_ROLES: dict[str, tuple[Entry, ...]] = {
    "product": (
        ("task-management-agent", "task-breakdown task-tracking work-items", None, None),  # 7
        ("scope-management-agent", "scope scope-creep out-of-scope", None, None),  # 8
        ("risk-management-agent", "risk risks risk-register mitigation", None, None),  # 9
        ("change-management-agent", "change-request change-management impact-analysis",
         None, None),  # 10
        ("feasibility-analyst", "feasibility feasible proof-of-concept", None, T.DEEP),  # 14
        ("documentation-researcher", "documentation-research library-docs vendor-docs",
         None, T.LIGHT),  # 16
        ("product-acceptance-agent", "product-acceptance sign-off uat", P.VERIFY, None),  # 150
        ("software-lifecycle-manager", "lifecycle sdlc end-of-life", P.RELEASE, None),  # 156
    ),
    "architecture": (
        ("frontend-architect", "frontend-architecture micro-frontends component-architecture",
         None, None),  # 30
        ("architecture-compliance-reviewer",
         "architecture-compliance architecture-conformance layering-violations",
         P.VERIFY, None),  # 92
    ),
    "frontend": (
        ("desktop-app-developer", "desktop electron tauri wpf winforms", None, None),  # 40
    ),
    "backend": (
        ("full-stack-developer", "full-stack fullstack", None, None),  # 36
        ("api-developer", "api-implementation endpoint-implementation", None, None),  # 41
        ("integration-developer", "integration-code connector-implementation third-party-api",
         None, None),  # 42
        ("code-generator", "codegen code-generation scaffold boilerplate", None, None),  # 47
        ("feature-implementer", "feature-implementation implement-feature", None, None),  # 50
    ),
    "data": (
        ("data-validation-agent", "data-validation data-quality validation-rules",
         None, None),  # 55
        ("database-monitoring-agent", "database-monitoring slow-query-log db-metrics",
         P.RELEASE, None),  # 126
    ),
    "ai": (
        # Designs multi-agent systems for user projects. It is a specialist only:
        # it cannot start, stop or direct Sati agents (no such tool exists for it).
        ("multi-agent-systems-engineer", "multi-agent agent-orchestration agentic",
         None, None),  # 146
        ("mcp-integration-engineer", "mcp model-context-protocol mcp-server", None,
         T.STANDARD),  # 147
        ("model-monitoring-agent", "model-monitoring model-drift drift", P.RELEASE,
         T.STANDARD),  # 149
    ),
    "quality": (
        ("qa-analyst", "qa-analysis test-strategy-analysis", None, None),  # 61
        ("test-case-generator", "test-cases test-case-design", None, None),  # 63
        ("manual-tester", "manual-testing exploratory-testing", None, None),  # 64
        ("functional-tester", "functional-testing functional-tests", None, None),  # 67
        ("selenium-automation-engineer", "selenium webdriver", None, None),  # 71
        ("compatibility-tester", "compatibility-testing device-matrix os-compatibility",
         None, None),  # 76
        ("cross-browser-tester", "cross-browser browser-compatibility safari firefox",
         None, None),  # 77
        ("bug-detector", "bug-detection find-bugs defect-detection", None, None),  # 80
        ("bug-reporter", "bug-report bug-reports issue-report", None, T.LIGHT),  # 81
        ("test-coverage-analyst", "coverage test-coverage coverage-gaps", None, None),  # 83
    ),
    "code-quality": (
        ("technical-debt-analyst", "technical-debt tech-debt", None, None),  # 88
        ("code-commenter", "code-comments docstrings commenting", P.BUILD, T.LIGHT),  # 138
    ),
    "devops": (
        ("build-automation-engineer", "build-automation build-scripts makefile", None, None),  # 107
        ("environment-config-agent", "environment-config env-vars dotenv "
         "configuration-management", None, None),  # 114
        ("version-control-agent", "version-control branching-strategy", None, None),  # 116
        ("git-management-agent", "git merge-conflict rebase", None, None),  # 117
        ("rollback-manager", "rollback roll-back revert-release", None, None),  # 118
        ("error-monitoring-agent", "error-monitoring sentry exception-tracking", None, None),  # 121
        ("root-cause-analyst", "root-cause rca", P.DESIGN, T.DEEP),  # 123: before the fix
        ("resource-utilisation-analyst", "resource-utilisation cpu-usage memory-usage capacity",
         None, None),  # 125
        ("automated-maintenance-agent", "automated-maintenance housekeeping "
         "scheduled-maintenance", None, None),  # 128
        ("deployment-readiness-reviewer", "deployment-readiness go-live-checklist",
         P.VERIFY, None),  # 151
        ("release-approval-agent", "release-approval release-gate", None, None),  # 152
        ("production-validation-agent", "production-validation smoke-test post-deploy",
         None, None),  # 153
    ),
    "docs-and-delivery": (
        ("user-manual-writer", "user-manual user-guide end-user-docs", None, None),  # 132
    ),
    # Dissertation to journal paper (audit/round-3/ACADEMIC_PUBLICATION_AUDIT.md).
    # No bare "journal" (sati/journal.py), "review" or "paper": code requests use them.
    # Words that only say the work is academic ("dissertation", "thesis") are not
    # triggers: sati.academic uses them to choose the plan's shape instead.
    "academic": (
        ("academic-researcher", "literature-review academic-research related-work "
         "research-gap research-contribution research-quality journal-paper "
         "journal-selection which-journal target-journal author-guidelines predatory",
         None, None),
        ("manuscript-editor", "proofread proofreading copy-edit copyedit academic-writing "
         "academic-tone", P.BUILD, T.STANDARD),
        ("citation-verifier", "citation citations references bibliography doi dois "
         "reference-list", P.VERIFY, T.LIGHT),
        ("manuscript-reviewer", "peer-review reviewer-comments journal-submission plagiarism "
         "paraphrase paraphrasing submission-ready", P.VERIFY, None),
    ),
}

# Domains that hold only added roles: (default phase, default tier).
ADDED_DOMAINS: dict[str, tuple[Phase, ModelTier]] = {
    "academic": (P.DISCOVERY, T.DEEP),
}


def _title(agent_id: str) -> str:
    return " ".join(part.capitalize() for part in agent_id.split("-"))


def _entries():
    for domain, (phase, tier, entries) in CATALOG.items():
        for entry in entries + ADDED_ROLES.get(domain, ()):
            yield domain, phase, tier, entry
    for domain, (phase, tier) in ADDED_DOMAINS.items():
        for entry in ADDED_ROLES[domain]:
            yield domain, phase, tier, entry


def build_specs() -> tuple[AgentSpec, ...]:
    """Expand the compact catalog (original agents plus added roles) into AgentSpecs."""
    specs = []
    for domain, phase, tier, (agent_id, triggers, phase_override, tier_override) in _entries():
        name = _title(agent_id)
        specs.append(AgentSpec(
            agent_id=agent_id,
            name=name,
            domain=domain,
            phase=phase_override or phase,
            triggers=frozenset(triggers.split()),
            tier=tier_override or tier,
            description=f"{name} ({domain}); handles: {triggers.replace(' ', ', ')}",
        ))
    return tuple(specs)
