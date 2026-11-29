# Sati platform audit report

Evidence: `audit/results.json` (per-agent live results), `audit/mapping.txt`, `audit/workflows/*.log`. Every status below comes from a recorded live run through the Master Orchestrator and the Claude-plan executor (no API key).

## A. Overall platform summary

| Measure | Count |
|---|---|
| Expected agents | 156 |
| Agents discovered in registry | 156 |
| Correctly registered (unique id, discoverable) | 156 |
| Correctly configured (prompt, role, schema) | 156 |
| Ready (executor and models available) | 156 |
| Operational | 154 |
| Partially Operational | 2 |
| Blocked | 0 |
| Failed | 0 |
| Disabled | 0 |
| Not tested | 0 |

Reconciliation: 154 + 2 + 0 + 0 + 0 + 0 = 156 of 156.

**Your 156-role inventory vs the registry:** EQUIVALENT 51, EXACT 29, MISSING 46, PARTIAL 30. See the mapping table at the end.

## B. Individual agent verification (all 156 registered agents)

| # | Agent ID | Name | Domain | Registered | Configured | Tested (live) | Status | Issues |
|---|---|---|---|---|---|---|---|---|
| 1 | `product-manager` | Product Manager | product | yes | yes | yes, sonnet-5-5, 5,346 tok, 118.0s | OPERATIONAL | - |
| 2 | `requirements-analyst` | Requirements Analyst | product | yes | yes | yes, sonnet-5-5, 5,494 tok, 95.9s | OPERATIONAL | - |
| 3 | `business-analyst` | Business Analyst | product | yes | yes | yes, sonnet-5-5, 5,354 tok, 135.3s | OPERATIONAL | - |
| 4 | `user-researcher` | User Researcher | product | yes | yes | yes, sonnet-5-5, 5,424 tok, 139.2s | OPERATIONAL | - |
| 5 | `competitor-analyst` | Competitor Analyst | product | yes | yes | yes, sonnet-5-5, 5,433 tok, 92.4s | OPERATIONAL | - |
| 6 | `market-researcher` | Market Researcher | product | yes | yes | yes, sonnet-5-5, 5,332 tok, 87.4s | OPERATIONAL | - |
| 7 | `product-strategist` | Product Strategist | product | yes | yes | yes, opus-5-5, 5,606 tok, 96.4s | OPERATIONAL | - |
| 8 | `stakeholder-liaison` | Stakeholder Liaison | product | yes | yes | yes, haiku-5-5, 6,214 tok, 81.6s | OPERATIONAL | - |
| 9 | `user-story-writer` | User Story Writer | product | yes | yes | yes, haiku-5-5, 5,862 tok, 25.1s | OPERATIONAL | - |
| 10 | `acceptance-criteria-author` | Acceptance Criteria Author | product | yes | yes | yes, haiku-5-5, 6,258 tok, 17.6s | OPERATIONAL | - |
| 11 | `roadmap-planner` | Roadmap Planner | product | yes | yes | yes, sonnet-5-5, 5,382 tok, 74.6s | OPERATIONAL | - |
| 12 | `pricing-strategist` | Pricing Strategist | product | yes | yes | yes, sonnet-5-5, 5,413 tok, 34.6s | OPERATIONAL | - |
| 13 | `software-architect` | Software Architect | architecture | yes | yes | yes, opus-5-5, 5,786 tok, 127.3s | OPERATIONAL | - |
| 14 | `solution-architect` | Solution Architect | architecture | yes | yes | yes, opus-5-5, 5,905 tok, 22.8s | OPERATIONAL | - |
| 15 | `database-architect` | Database Architect | architecture | yes | yes | yes, opus-5-5, 6,097 tok, 66.8s | OPERATIONAL | - |
| 16 | `api-designer` | Api Designer | architecture | yes | yes | yes, opus-5-5, 5,879 tok, 81.1s | OPERATIONAL | - |
| 17 | `system-designer` | System Designer | architecture | yes | yes | yes, opus-5-5, 5,956 tok, 145.9s | OPERATIONAL | - |
| 18 | `cloud-architect` | Cloud Architect | architecture | yes | yes | yes, opus-5-5, 5,943 tok, 178.4s | OPERATIONAL | - |
| 19 | `integration-architect` | Integration Architect | architecture | yes | yes | yes, opus-5-5, 5,648 tok, 156.3s | OPERATIONAL | - |
| 20 | `event-driven-architect` | Event Driven Architect | architecture | yes | yes | yes, opus-5-5, 5,841 tok, 126.5s | OPERATIONAL | - |
| 21 | `microservices-architect` | Microservices Architect | architecture | yes | yes | yes, opus-5-5, 6,001 tok, 104.0s | OPERATIONAL | - |
| 22 | `domain-modeler` | Domain Modeler | architecture | yes | yes | yes, opus-5-5, 5,883 tok, 112.0s | OPERATIONAL | - |
| 23 | `tech-stack-advisor` | Tech Stack Advisor | architecture | yes | yes | yes, sonnet-5-5, 5,571 tok, 138.3s | OPERATIONAL | - |
| 24 | `scalability-planner` | Scalability Planner | architecture | yes | yes | yes, opus-5-5, 5,680 tok, 152.5s | OPERATIONAL | - |
| 25 | `ui-ux-designer` | Ui Ux Designer | design | yes | yes | yes, sonnet-5-5, 5,345 tok, 123.4s | OPERATIONAL | - |
| 26 | `interaction-designer` | Interaction Designer | design | yes | yes | yes, sonnet-5-5, 5,332 tok, 120.9s | OPERATIONAL | - |
| 27 | `visual-designer` | Visual Designer | design | yes | yes | yes, sonnet-5-5, 5,381 tok, 121.6s | OPERATIONAL | - |
| 28 | `design-system-engineer` | Design System Engineer | design | yes | yes | yes, sonnet-5-5, 5,418 tok, 119.2s | OPERATIONAL | - |
| 29 | `accessibility-specialist` | Accessibility Specialist | design | yes | yes | yes, sonnet-5-5, 5,543 tok, 74.0s | OPERATIONAL | - |
| 30 | `ux-writer` | Ux Writer | design | yes | yes | yes, haiku-5-5, 6,012 tok, 83.6s | OPERATIONAL | - |
| 31 | `prototyper` | Prototyper | design | yes | yes | yes, sonnet-5-5, 5,434 tok, 93.1s | OPERATIONAL | - |
| 32 | `information-architect` | Information Architect | design | yes | yes | yes, sonnet-5-5, 5,391 tok, 130.8s | OPERATIONAL | - |
| 33 | `motion-designer` | Motion Designer | design | yes | yes | yes, sonnet-5-5, 5,461 tok, 53.1s | OPERATIONAL | - |
| 34 | `usability-tester` | Usability Tester | design | yes | yes | yes, sonnet-5-5, 5,521 tok, 53.2s | OPERATIONAL | - |
| 35 | `brand-designer` | Brand Designer | design | yes | yes | yes, sonnet-5-5, 5,377 tok, 58.1s | OPERATIONAL | - |
| 36 | `responsive-layout-specialist` | Responsive Layout Specialist | design | yes | yes | yes, sonnet-5-5, 5,417 tok, 135.9s | OPERATIONAL | - |
| 37 | `frontend-developer` | Frontend Developer | frontend | yes | yes | yes, sonnet-5-5, 5,553 tok, 88.9s | OPERATIONAL | - |
| 38 | `react-developer` | React Developer | frontend | yes | yes | yes, sonnet-5-5, 5,426 tok, 63.8s | OPERATIONAL | - |
| 39 | `vue-developer` | Vue Developer | frontend | yes | yes | yes, sonnet-5-5, 5,309 tok, 21.8s | OPERATIONAL | - |
| 40 | `angular-developer` | Angular Developer | frontend | yes | yes | yes, sonnet-5-5, 5,506 tok, 64.2s | OPERATIONAL | - |
| 41 | `nextjs-developer` | Nextjs Developer | frontend | yes | yes | yes, sonnet-5-5, 5,471 tok, 74.9s | OPERATIONAL | - |
| 42 | `svelte-developer` | Svelte Developer | frontend | yes | yes | yes, sonnet-5-5, 5,553 tok, 56.3s | OPERATIONAL | - |
| 43 | `css-specialist` | Css Specialist | frontend | yes | yes | yes, sonnet-5-5, 5,660 tok, 75.8s | OPERATIONAL | - |
| 44 | `state-management-specialist` | State Management Specialist | frontend | yes | yes | yes, sonnet-5-5, 5,654 tok, 106.0s | OPERATIONAL | - |
| 45 | `web-performance-engineer` | Web Performance Engineer | frontend | yes | yes | yes, sonnet-5-5, 5,651 tok, 136.0s | OPERATIONAL | - |
| 46 | `typescript-developer` | Typescript Developer | frontend | yes | yes | yes, sonnet-5-5, 5,433 tok, 110.5s | OPERATIONAL | - |
| 47 | `pwa-developer` | Pwa Developer | frontend | yes | yes | yes, sonnet-5-5, 5,511 tok, 22.2s | OPERATIONAL | - |
| 48 | `frontend-i18n-specialist` | Frontend I18n Specialist | frontend | yes | yes | yes, sonnet-5-5, 5,629 tok, 92.2s | OPERATIONAL | - |
| 49 | `backend-developer` | Backend Developer | backend | yes | yes | yes, sonnet-5-5, 5,571 tok, 88.9s | OPERATIONAL | - |
| 50 | `python-developer` | Python Developer | backend | yes | yes | yes, sonnet-5-5, 5,571 tok, 10.8s | OPERATIONAL | - |
| 51 | `fastapi-developer` | Fastapi Developer | backend | yes | yes | yes, sonnet-5-5, 5,537 tok, 103.6s | OPERATIONAL | - |
| 52 | `django-developer` | Django Developer | backend | yes | yes | yes, sonnet-5-5, 5,351 tok, 9.5s | OPERATIONAL | - |
| 53 | `node-developer` | Node Developer | backend | yes | yes | yes, sonnet-5-5, 5,573 tok, 74.0s | OPERATIONAL | - |
| 54 | `java-spring-developer` | Java Spring Developer | backend | yes | yes | yes, sonnet-5-5, 5,528 tok, 19.3s | OPERATIONAL | - |
| 55 | `go-developer` | Go Developer | backend | yes | yes | yes, sonnet-5-5, 5,642 tok, 11.4s | OPERATIONAL | reclassified after harness fix |
| 56 | `rust-developer` | Rust Developer | backend | yes | yes | yes, sonnet-5-5, 5,580 tok, 49.4s | OPERATIONAL | - |
| 57 | `dotnet-developer` | Dotnet Developer | backend | yes | yes | yes, sonnet-5-5, 5,584 tok, 109.0s | OPERATIONAL | - |
| 58 | `php-developer` | Php Developer | backend | yes | yes | yes, sonnet-5-5, 5,763 tok, 56.7s | OPERATIONAL | - |
| 59 | `graphql-developer` | Graphql Developer | backend | yes | yes | yes, sonnet-5-5, 5,504 tok, 10.3s | OPERATIONAL | - |
| 60 | `realtime-websocket-developer` | Realtime Websocket Developer | backend | yes | yes | yes, sonnet-5-5, 5,703 tok, 88.1s | OPERATIONAL | - |
| 61 | `database-engineer` | Database Engineer | data | yes | yes | yes, sonnet-5-5, 5,827 tok, 87.3s | OPERATIONAL | - |
| 62 | `data-migration-agent` | Data Migration Agent | data | yes | yes | yes, sonnet-5-5, 5,714 tok, 52.3s | OPERATIONAL | - |
| 63 | `sql-optimizer` | Sql Optimizer | data | yes | yes | yes, sonnet-5-5, 5,683 tok, 11.4s | OPERATIONAL | - |
| 64 | `data-pipeline-agent` | Data Pipeline Agent | data | yes | yes | yes, sonnet-5-5, 5,809 tok, 84.3s | OPERATIONAL | - |
| 65 | `etl-engineer` | Etl Engineer | data | yes | yes | yes, sonnet-5-5, 5,754 tok, 91.9s | OPERATIONAL | - |
| 66 | `data-warehouse-engineer` | Data Warehouse Engineer | data | yes | yes | yes, sonnet-5-5, 5,763 tok, 100.5s | OPERATIONAL | - |
| 67 | `nosql-specialist` | Nosql Specialist | data | yes | yes | yes, sonnet-5-5, 5,338 tok, 122.1s | OPERATIONAL | - |
| 68 | `cache-engineer` | Cache Engineer | data | yes | yes | yes, sonnet-5-5, 5,288 tok, 87.1s | OPERATIONAL | - |
| 69 | `search-engineer` | Search Engineer | data | yes | yes | yes, sonnet-5-5, 5,688 tok, 80.3s | OPERATIONAL | - |
| 70 | `data-modeler` | Data Modeler | data | yes | yes | yes, sonnet-5-5, 5,743 tok, 113.1s | OPERATIONAL | - |
| 71 | `analytics-engineer` | Analytics Engineer | data | yes | yes | yes, sonnet-5-5, 5,626 tok, 94.4s | OPERATIONAL | - |
| 72 | `stream-processing-engineer` | Stream Processing Engineer | data | yes | yes | yes, sonnet-5-5, 4,892 tok, 75.8s | OPERATIONAL | - |
| 73 | `mobile-app-developer` | Mobile App Developer | mobile | yes | yes | yes, sonnet-5-5, 5,934 tok, 76.2s | OPERATIONAL | - |
| 74 | `ios-developer` | Ios Developer | mobile | yes | yes | yes, sonnet-5-5, 5,822 tok, 45.0s | OPERATIONAL | - |
| 75 | `android-developer` | Android Developer | mobile | yes | yes | yes, sonnet-5-5, 5,599 tok, 61.3s | OPERATIONAL | - |
| 76 | `flutter-developer` | Flutter Developer | mobile | yes | yes | yes, sonnet-5-5, 5,551 tok, 10.3s | OPERATIONAL | - |
| 77 | `react-native-developer` | React Native Developer | mobile | yes | yes | yes, sonnet-5-5, 5,791 tok, 85.3s | OPERATIONAL | - |
| 78 | `mobile-ui-specialist` | Mobile Ui Specialist | mobile | yes | yes | yes, sonnet-5-5, 5,706 tok, 73.1s | OPERATIONAL | - |
| 79 | `push-notification-engineer` | Push Notification Engineer | mobile | yes | yes | yes, sonnet-5-5, 5,130 tok, 65.4s | OPERATIONAL | - |
| 80 | `offline-sync-engineer` | Offline Sync Engineer | mobile | yes | yes | yes, sonnet-5-5, 12,406 tok, 96.9s | OPERATIONAL | - |
| 81 | `app-store-release-agent` | App Store Release Agent | mobile | yes | yes | yes, sonnet-5-5, 5,229 tok, 121.8s | OPERATIONAL | - |
| 82 | `mobile-performance-engineer` | Mobile Performance Engineer | mobile | yes | yes | yes, sonnet-5-5, 5,555 tok, 71.8s | OPERATIONAL | - |
| 83 | `wearables-developer` | Wearables Developer | mobile | yes | yes | yes, sonnet-5-5, 5,405 tok, 59.7s | OPERATIONAL | - |
| 84 | `mobile-security-specialist` | Mobile Security Specialist | mobile | yes | yes | yes, opus-5-5, 5,959 tok, 94.1s | OPERATIONAL | - |
| 85 | `ml-engineer` | Ml Engineer | ai | yes | yes | yes, opus-5-5, 5,586 tok, 110.3s | OPERATIONAL | - |
| 86 | `mlops-agent` | Mlops Agent | ai | yes | yes | yes, opus-5-5, 5,509 tok, 50.3s | OPERATIONAL | - |
| 87 | `llm-integration-engineer` | Llm Integration Engineer | ai | yes | yes | yes, opus-5-5, 5,764 tok, 30.1s | OPERATIONAL | - |
| 88 | `prompt-engineer` | Prompt Engineer | ai | yes | yes | yes, sonnet-5-5, 5,434 tok, 87.8s | OPERATIONAL | - |
| 89 | `rag-engineer` | Rag Engineer | ai | yes | yes | yes, opus-5-5, 5,888 tok, 81.6s | OPERATIONAL | - |
| 90 | `data-scientist` | Data Scientist | ai | yes | yes | yes, opus-5-5, 6,950 tok, 147.1s | OPERATIONAL | - |
| 91 | `model-evaluator` | Model Evaluator | ai | yes | yes | yes, opus-5-5, 5,716 tok, 131.3s | OPERATIONAL | - |
| 92 | `computer-vision-engineer` | Computer Vision Engineer | ai | yes | yes | yes, opus-5-5, 5,633 tok, 132.7s | OPERATIONAL | - |
| 93 | `nlp-engineer` | Nlp Engineer | ai | yes | yes | yes, opus-5-5, 5,557 tok, 87.4s | OPERATIONAL | - |
| 94 | `recommendation-engineer` | Recommendation Engineer | ai | yes | yes | yes, opus-5-5, 5,651 tok, 94.1s | PARTIALLY OPERATIONAL | failed check: role_relevant; manual review: on-role |
| 95 | `feature-store-engineer` | Feature Store Engineer | ai | yes | yes | yes, sonnet-5-5, 5,432 tok, 93.3s | OPERATIONAL | - |
| 96 | `ai-safety-reviewer` | Ai Safety Reviewer | ai | yes | yes | yes, opus-5-5, 5,600 tok, 115.8s | OPERATIONAL | - |
| 97 | `authentication-authorisation-agent` | Authentication Authorisation Agent | security | yes | yes | yes, opus-5-5, 5,791 tok, 116.0s | OPERATIONAL | - |
| 98 | `api-security-agent` | Api Security Agent | security | yes | yes | yes, opus-5-5, 5,789 tok, 111.3s | OPERATIONAL | - |
| 99 | `appsec-reviewer` | Appsec Reviewer | security | yes | yes | yes, opus-5-5, 5,663 tok, 46.4s | OPERATIONAL | - |
| 100 | `penetration-tester` | Penetration Tester | security | yes | yes | yes, opus-5-5, 5,721 tok, 32.9s | OPERATIONAL | - |
| 101 | `threat-modeler` | Threat Modeler | security | yes | yes | yes, opus-5-5, 5,787 tok, 57.7s | OPERATIONAL | - |
| 102 | `secrets-manager` | Secrets Manager | security | yes | yes | yes, opus-5-5, 5,460 tok, 83.4s | OPERATIONAL | - |
| 103 | `dependency-auditor` | Dependency Auditor | security | yes | yes | yes, sonnet-5-5, 5,207 tok, 105.4s | OPERATIONAL | - |
| 104 | `compliance-officer` | Compliance Officer | security | yes | yes | yes, opus-5-5, 5,851 tok, 89.7s | OPERATIONAL | - |
| 105 | `privacy-engineer` | Privacy Engineer | security | yes | yes | yes, opus-5-5, 5,753 tok, 104.4s | OPERATIONAL | - |
| 106 | `cryptography-specialist` | Cryptography Specialist | security | yes | yes | yes, opus-5-5, 5,516 tok, 130.1s | OPERATIONAL | - |
| 107 | `cloud-security-engineer` | Cloud Security Engineer | security | yes | yes | yes, opus-5-5, 5,704 tok, 130.8s | OPERATIONAL | - |
| 108 | `incident-responder` | Incident Responder | security | yes | yes | yes, opus-5-5, 5,710 tok, 111.0s | OPERATIONAL | - |
| 109 | `qa-manager` | Qa Manager | quality | yes | yes | yes, sonnet-5-5, 5,635 tok, 117.1s | OPERATIONAL | - |
| 110 | `unit-testing-agent` | Unit Testing Agent | quality | yes | yes | yes, sonnet-5-5, 5,873 tok, 60.6s | OPERATIONAL | - |
| 111 | `integration-testing-agent` | Integration Testing Agent | quality | yes | yes | yes, sonnet-5-5, 5,621 tok, 115.5s | OPERATIONAL | - |
| 112 | `e2e-testing-agent` | E2e Testing Agent | quality | yes | yes | yes, sonnet-5-5, 5,337 tok, 87.8s | OPERATIONAL | - |
| 113 | `performance-tester` | Performance Tester | quality | yes | yes | yes, sonnet-5-5, 5,485 tok, 134.7s | OPERATIONAL | - |
| 114 | `load-tester` | Load Tester | quality | yes | yes | yes, sonnet-5-5, 5,508 tok, 87.7s | OPERATIONAL | - |
| 115 | `regression-tester` | Regression Tester | quality | yes | yes | yes, sonnet-5-5, 5,636 tok, 50.6s | OPERATIONAL | - |
| 116 | `test-automation-engineer` | Test Automation Engineer | quality | yes | yes | yes, sonnet-5-5, 5,722 tok, 62.4s | OPERATIONAL | - |
| 117 | `contract-tester` | Contract Tester | quality | yes | yes | yes, sonnet-5-5, 5,740 tok, 85.9s | OPERATIONAL | - |
| 118 | `visual-regression-tester` | Visual Regression Tester | quality | yes | yes | yes, sonnet-5-5, 5,379 tok, 53.9s | OPERATIONAL | - |
| 119 | `mutation-tester` | Mutation Tester | quality | yes | yes | yes, sonnet-5-5, 5,644 tok, 33.7s | OPERATIONAL | - |
| 120 | `test-data-engineer` | Test Data Engineer | quality | yes | yes | yes, haiku-5-5, 8,136 tok, 48.8s | OPERATIONAL | - |
| 121 | `devops-engineer` | Devops Engineer | devops | yes | yes | yes, sonnet-5-5, 5,509 tok, 71.7s | OPERATIONAL | - |
| 122 | `docker-agent` | Docker Agent | devops | yes | yes | yes, sonnet-5-5, 5,250 tok, 26.8s | OPERATIONAL | - |
| 123 | `kubernetes-agent` | Kubernetes Agent | devops | yes | yes | yes, sonnet-5-5, 5,393 tok, 82.8s | OPERATIONAL | - |
| 124 | `ci-cd-engineer` | Ci Cd Engineer | devops | yes | yes | yes, sonnet-5-5, 5,492 tok, 86.4s | OPERATIONAL | - |
| 125 | `terraform-agent` | Terraform Agent | devops | yes | yes | yes, sonnet-5-5, 5,351 tok, 80.9s | OPERATIONAL | - |
| 126 | `cloud-deployment-agent` | Cloud Deployment Agent | devops | yes | yes | yes, sonnet-5-5, 5,367 tok, 51.8s | OPERATIONAL | - |
| 127 | `site-reliability-engineer` | Site Reliability Engineer | devops | yes | yes | yes, opus-5-5, 5,841 tok, 23.1s | OPERATIONAL | - |
| 128 | `monitoring-agent` | Monitoring Agent | devops | yes | yes | yes, sonnet-5-5, 5,449 tok, 16.7s | OPERATIONAL | - |
| 129 | `logging-agent` | Logging Agent | devops | yes | yes | yes, sonnet-5-5, 5,326 tok, 110.0s | OPERATIONAL | - |
| 130 | `release-manager` | Release Manager | devops | yes | yes | yes, sonnet-5-5, 5,379 tok, 75.9s | OPERATIONAL | - |
| 131 | `cost-optimisation-agent` | Cost Optimisation Agent | devops | yes | yes | yes, sonnet-5-5, 5,527 tok, 126.8s | OPERATIONAL | - |
| 132 | `backup-recovery-agent` | Backup Recovery Agent | devops | yes | yes | yes, sonnet-5-5, 5,560 tok, 84.0s | OPERATIONAL | - |
| 133 | `code-review-agent` | Code Review Agent | code-quality | yes | yes | yes, sonnet-5-5, 5,325 tok, 86.5s | OPERATIONAL | - |
| 134 | `refactoring-agent` | Refactoring Agent | code-quality | yes | yes | yes, sonnet-5-5, 5,002 tok, 79.7s | OPERATIONAL | - |
| 135 | `static-analysis-agent` | Static Analysis Agent | code-quality | yes | yes | yes, haiku-5-5, 22,080 tok, 74.5s | OPERATIONAL | - |
| 136 | `build-error-resolver` | Build Error Resolver | code-quality | yes | yes | yes, sonnet-5-5, 5,085 tok, 60.3s | OPERATIONAL | - |
| 137 | `dead-code-cleaner` | Dead Code Cleaner | code-quality | yes | yes | yes, haiku-5-5, 6,022 tok, 64.0s | OPERATIONAL | - |
| 138 | `performance-optimiser` | Performance Optimiser | code-quality | yes | yes | yes, opus-5-5, 6,373 tok, 79.6s | OPERATIONAL | - |
| 139 | `dependency-upgrader` | Dependency Upgrader | code-quality | yes | yes | yes, sonnet-5-5, 4,983 tok, 101.2s | OPERATIONAL | - |
| 140 | `code-standards-enforcer` | Code Standards Enforcer | code-quality | yes | yes | yes, haiku-5-5, 6,676 tok, 95.1s | OPERATIONAL | - |
| 141 | `type-safety-reviewer` | Type Safety Reviewer | code-quality | yes | yes | yes, sonnet-5-5, 5,353 tok, 75.6s | OPERATIONAL | - |
| 142 | `concurrency-reviewer` | Concurrency Reviewer | code-quality | yes | yes | yes, opus-5-5, 5,900 tok, 72.8s | OPERATIONAL | - |
| 143 | `error-handling-reviewer` | Error Handling Reviewer | code-quality | yes | yes | yes, sonnet-5-5, 5,284 tok, 71.1s | OPERATIONAL | - |
| 144 | `legacy-modernisation-agent` | Legacy Modernisation Agent | code-quality | yes | yes | yes, opus-5-5, 5,721 tok, 87.3s | OPERATIONAL | - |
| 145 | `documentation-agent` | Documentation Agent | docs-and-delivery | yes | yes | yes, haiku-5-5, 6,874 tok, 72.9s | OPERATIONAL | - |
| 146 | `api-docs-writer` | Api Docs Writer | docs-and-delivery | yes | yes | yes, haiku-5-5, 6,795 tok, 101.3s | OPERATIONAL | - |
| 147 | `technical-writer` | Technical Writer | docs-and-delivery | yes | yes | yes, haiku-5-5, 6,510 tok, 68.6s | PARTIALLY OPERATIONAL | failed check: role_relevant; manual review: on-role |
| 148 | `changelog-writer` | Changelog Writer | docs-and-delivery | yes | yes | yes, haiku-5-5, 5,598 tok, 68.1s | OPERATIONAL | - |
| 149 | `onboarding-guide-writer` | Onboarding Guide Writer | docs-and-delivery | yes | yes | yes, haiku-5-5, 7,123 tok, 78.6s | OPERATIONAL | - |
| 150 | `architecture-decision-recorder` | Architecture Decision Recorder | docs-and-delivery | yes | yes | yes, haiku-5-5, 6,419 tok, 115.7s | OPERATIONAL | - |
| 151 | `knowledge-base-curator` | Knowledge Base Curator | docs-and-delivery | yes | yes | yes, haiku-5-5, 6,259 tok, 119.8s | OPERATIONAL | - |
| 152 | `localisation-agent` | Localisation Agent | docs-and-delivery | yes | yes | yes, sonnet-5-5, 5,469 tok, 54.4s | OPERATIONAL | - |
| 153 | `seo-specialist` | Seo Specialist | docs-and-delivery | yes | yes | yes, sonnet-5-5, 5,454 tok, 56.4s | OPERATIONAL | - |
| 154 | `project-manager` | Project Manager | docs-and-delivery | yes | yes | yes, sonnet-5-5, 5,480 tok, 120.7s | OPERATIONAL | - |
| 155 | `scrum-master` | Scrum Master | docs-and-delivery | yes | yes | yes, haiku-5-5, 6,119 tok, 68.2s | OPERATIONAL | first attempt FAILED (eported error_max_structured_output_retries:); retest passed |
| 156 | `support-runbook-writer` | Support Runbook Writer | docs-and-delivery | yes | yes | yes, haiku-5-5, 6,064 tok, 8.7s | OPERATIONAL | - |

## C. Master Orchestrator report

| Capability | Result | Evidence |
|---|---|---|
| Task analysis | Working | 5 workflows analysed; complexity and stages produced |
| Agent selection | Working, with quality gaps | 2-10 of 156 agents per workflow; wrong specialist in workflows 1, 3, 5 (issue register) |
| Activation | Working | 156 agents activated via single-agent plans; lifecycle INACTIVE→SELECTED→QUEUED→ACTIVE→REVIEW→COMPLETED recorded per agent |
| Delegation and context passing | Working | later stages built on earlier digests (e.g. workflow 3 reviewers confirmed the developer's fix) |
| Parallel coordination | Working | stages ran up to 4 agents concurrently |
| Reassessment | Working | specialists added on request in workflows 1, 2, 4, 5 |
| Consolidation | Working | per-run reports and dashboards (lost twice to the encoding crash, now fixed) |
| Permission enforcement (sati run) | Enforced | specialists get Read/Grep/Glob (+Edit/Write with --allow-edits); no agent-launch or shell tool |
| Permission enforcement (/sati) | Instruction only | open HIGH issue |
| Human approval | Working | REVIEW denies without a human; sensitive actions were flagged (e.g. security_decision, architecture_change) and gated |

## D. Claude execution report

- **Mechanism:** each agent runs as a lean `claude -p` session using the Claude Code sign-in (Claude plan). API-key variables are removed from the child environment.
- **Connection:** working for all live runs.
- **Models executed:** claude-sonnet-5-5 (101), claude-opus-5-5 (38), claude-haiku-5-5 (17).
- **Session handling:** one stateless session per agent; no session persistence.
- **Usage restrictions:** plan session limits hit twice (HTTP 429); affected agents were marked BLOCKED and later resumed successfully.
- **Limitations:** no per-call max-token cap through the CLI; exact pre-call token counting needs the API (not used); agents have no shell.

## E. End-to-end workflow testing

| Scenario | Agents run | Execution | Validation | Tokens | Issues |
|---|---|---|---|---|---|
| 1. Simple feature | requirements-analyst, unit-testing-agent (+ python-developer added by reassessment) | All agents COMPLETED (requirements-analyst succeeded on retry). The CLI then crashed while printing the report (encoding bug, since fixed), so metrics were lost. | PASS: hidden acceptance test count_by_tag() passed; 3/3 tests pass. | not recorded (run crashed before the report) | No coding agent selected initially (no technology keyword); a read-only discovery agent tried to implement and reported blocked. |
| 2. Full-stack CRUD | requirements-analyst, software-architect, api-designer, design-system-engineer, frontend-developer, backend-developer, unit-testing-agent, integration-testing-agent, code-review-agent (+ appsec-reviewer) | All 10 agents COMPLETED. Report and metrics lost to the same encoding crash. | PASS (2/2 hidden tests) after accepting create() returning the created task (the request did not fix the return type). Agent-written tests: 31/34 pass. | not recorded (run crashed before the report) | 3 agent-written API edge-case tests fail (huge id, PATCH null values, limits). Testing agents cannot execute tests, so this went undetected. |
| 3. Bug fixing | requirements-analyst, software-architect, frontend-developer, unit-testing-agent, regression-tester, code-review-agent | SUCCESS. Root cause (end = start + page_size + 1) identified and fixed with a one-token change; regression test added. | PASS: hidden regression tests pass; 3/3 tests pass. | 88,971 in / 7,064 out (measured) | frontend-developer was selected for a Python bug (trigger word 'page'). |
| 4. Security assessment | appsec-reviewer (+ backend-developer, database-architect, authentication-authorisation-agent added by reassessment) | SUCCESS. No code changed. | PASS: SQL injection (search_notes f-string) and hardcoded live API key reported with code evidence and remediation. | 38,354 in / 8,790 out (measured) | None. |
| 5. Documentation | documentation-agent, technical-writer, user-researcher (+ appsec-reviewer, requirements-analyst) | INCOMPLETE: user-researcher (read-only discovery agent) could not write files. | PASS: technical doc covers all 4 functions; user guide covers the 3 user-facing ones; appsec-reviewer verified no secret is reproduced. | 161,758 in / 25,129 out (measured) | 'user guide' matched user-researcher; documentation-agent and technical-writer both wrote a technical doc (duplicate work, duplicate file). |

In every workflow the remaining 146-155 agents stayed INACTIVE.

## F. Performance and optimisation (measured unless stated)

- Total tokens for the 156-agent audit: **907,215** (average 5,815 per agent).
- Execution time per agent: average 83s, maximum 178.4s, 4 in parallel.
- Lean sessions: ~9.4K input tokens for a trivial call vs ~136K for a default session on this machine (measured).
- Duplicate activations: none in the audit; one duplicate artefact in workflow 5.
- Repeated calls: 1 audit retest (scrum-master); retries in workflows 1 and 5.
- Cache: disabled for the audit on purpose (every result is a fresh execution).
- Planted off-by-one bug found by 24/24 quality and code-quality agents.
- Simulated (not measured): context and routing savings in docs/OPTIMISATION.md.

## G. Technical issue register

| Severity | State | Issue | Evidence | Root cause | Correction |
|---|---|---|---|---|---|
| HIGH | FIXED | CLI crashed printing agent output (UnicodeEncodeError, cp1252) | Workflows 1 and 2 aborted while printing; report and metrics lost. | Windows defaults redirected stdout to cp1252; agent output contains '→', '≤'. | cli.main now forces UTF-8 with replacement; regression test added. |
| HIGH | OPEN | Verification agents cannot run tests | Workflow 2: 3 of 34 agent-written tests fail and no agent noticed. | Claude Code executor gives no shell tool (by design, for safety). | Let the Master run the project's test command in the sandbox after VERIFY stages and feed failures back, or grant VERIFY agents a test-only command allowlist. |
| HIGH | OPEN | With --allow-edits, file edits happen before human approval | Edits are written inside the agent session; the approval gate reviews afterwards. | Claude Code applies edits during the session (acceptEdits). | Run edit-capable agents in a git worktree or copy and apply the diff only after approval; until then use --allow-edits only in sandboxes. |
| HIGH | OPEN (user deferred fix) | /sati mode: 'do not start other agents' is an instruction only | Specialists launched via /sati use general-purpose agents. | No restricted agent definition is installed. | Install one sati-specialist agent definition without agent-launch tools (proposed, not approved). |
| HIGH | OPEN (needs decision) | Registry does not match the requested 156-role inventory | 29 exact, 51 equivalent, 30 partial, 46 missing roles; 64 registry agents not listed. | The registry was designed before this inventory was supplied. | Decide whether to add the 46 missing roles (no existing agent changed). |
| MEDIUM | FIXED | Two agents unreachable from their own keywords | integration-testing-agent, test-automation-engineer never matched directly. | 'tests'->'testing' normalisation ran before word pairs were built. | Pairs built from raw and normalised words; test covers all 156 agents. |
| MEDIUM | FIXED | Stopped failed agents lost their error | STOPPED runs showed no reason. | transition() cleared error when stopping. | Error kept on stop; regression test added. |
| MEDIUM | OPEN | Agent selection picks wrong specialists for generic words | Workflows 1, 3 and 5 (see section E). | Generic triggers ('page', 'user', 'add') and no file-extension awareness. | Remove generic triggers; map '.py'/'.ts' mentions to language agents; route write tasks away from read-only phases. |
| MEDIUM | OPEN | Overlapping documentation agents duplicate work | Workflow 5 produced two technical docs. | documentation-agent and technical-writer both selected; no overlap rule. | Add a companion/overlap rule: one documentation writer per artefact. |
| MEDIUM | OPEN | Upfront estimates understate Claude Code usage | Plan estimate ~55K vs ~248K measured for the 9-agent auth run. | Per-session context (~4-10K) and multi-turn file reading are not modelled. | Add a per-session overhead and per-turn factor for the claude-code executor. |
| LOW | MITIGATED | Occasional structured-output failure | scrum-master: error_max_structured_output_retries (1 of 157 audit calls). | Model did not return schema-valid JSON within CLI retries. | Normal runs retry on a stronger model; audit retest passed. |
| LOW | OPEN | Audit role-keyword check has false negatives | go-developer (fixed), recommendation-engineer, technical-writer. | Keyword-based validation. | Add synonyms per domain; keep manual review for misses. |
| INFORMATIONAL | - | Claude plan session limits interrupt long runs | Two 429 session-limit stops (resets 10:30pm and 3:30am Europe/London). | Plan usage limits. | Audit resumes BLOCKED agents; schedule large runs across windows. |

## H. Recommended action plan

1. Let the Master run the project's tests after VERIFY stages (HIGH).
2. Apply edits only after approval, via a worktree or diff (HIGH).
3. Install the restricted sati-specialist definition for /sati (HIGH, needs approval).
4. Decide on the 46 missing inventory roles (HIGH, needs decision).
5. Tighten triggers and add file-extension routing (MEDIUM).
6. Add an overlap rule for documentation agents (MEDIUM).
7. Model Claude Code session overhead in estimates (MEDIUM).

## Appendix: your 156-role inventory mapped to registered agents

| Your # | Your agent | Registered agent | Match | Live status |
|---|---|---|---|---|
| 1 | Project Manager Agent | `project-manager` | EXACT | OPERATIONAL |
| 2 | Product Manager Agent | `product-manager` | EXACT | OPERATIONAL |
| 3 | Business Analyst Agent | `business-analyst` | EXACT | OPERATIONAL |
| 4 | Requirements Analyst Agent | `requirements-analyst` | EXACT | OPERATIONAL |
| 5 | Scrum Master Agent | `scrum-master` | EXACT | OPERATIONAL |
| 6 | Project Planning Agent | `roadmap-planner` | PARTIAL | OPERATIONAL |
| 7 | Task Management Agent | - | MISSING | - |
| 8 | Scope Management Agent | - | MISSING | - |
| 9 | Risk Management Agent | - | MISSING | - |
| 10 | Change Management Agent | - | MISSING | - |
| 11 | Research Agent | `market-researcher` | PARTIAL | OPERATIONAL |
| 12 | Technical Research Agent | `tech-stack-advisor` | PARTIAL | OPERATIONAL |
| 13 | Competitor Analysis Agent | `competitor-analyst` | EQUIVALENT | OPERATIONAL |
| 14 | Feasibility Analysis Agent | - | MISSING | - |
| 15 | Technology Selection Agent | `tech-stack-advisor` | EQUIVALENT | OPERATIONAL |
| 16 | Documentation Research Agent | - | MISSING | - |
| 17 | Software Architect Agent | `software-architect` | EXACT | OPERATIONAL |
| 18 | Solution Architect Agent | `solution-architect` | EXACT | OPERATIONAL |
| 19 | System Design Agent | `system-designer` | EQUIVALENT | OPERATIONAL |
| 20 | Microservices Architect Agent | `microservices-architect` | EXACT | OPERATIONAL |
| 21 | API Architect Agent | `api-designer` | EQUIVALENT | OPERATIONAL |
| 22 | Database Architect Agent | `database-architect` | EXACT | OPERATIONAL |
| 23 | Cloud Architect Agent | `cloud-architect` | EXACT | OPERATIONAL |
| 24 | Integration Architect Agent | `integration-architect` | EXACT | OPERATIONAL |
| 25 | Scalability Architect Agent | `scalability-planner` | EQUIVALENT | OPERATIONAL |
| 26 | UI Designer Agent | `ui-ux-designer` | EQUIVALENT | OPERATIONAL |
| 27 | UX Designer Agent | `interaction-designer` | PARTIAL | OPERATIONAL |
| 28 | Wireframe Agent | `prototyper` | PARTIAL | OPERATIONAL |
| 29 | Prototyping Agent | `prototyper` | EQUIVALENT | OPERATIONAL |
| 30 | Frontend Architecture Agent | - | MISSING | - |
| 31 | Frontend Developer Agent | `frontend-developer` | EXACT | OPERATIONAL |
| 32 | Responsive Design Agent | `responsive-layout-specialist` | EQUIVALENT | OPERATIONAL |
| 33 | Accessibility Agent | `accessibility-specialist` | EQUIVALENT | OPERATIONAL |
| 34 | Design System Agent | `design-system-engineer` | EQUIVALENT | OPERATIONAL |
| 35 | Animation and Interaction Agent | `motion-designer` | EQUIVALENT | OPERATIONAL |
| 36 | Full-Stack Developer Agent | - | MISSING | - |
| 37 | Backend Developer Agent | `backend-developer` | EXACT | OPERATIONAL |
| 38 | Frontend Developer Agent | `frontend-developer` | EXACT | OPERATIONAL |
| 39 | Mobile App Developer Agent | `mobile-app-developer` | EXACT | OPERATIONAL |
| 40 | Desktop Application Developer Agent | - | MISSING | - |
| 41 | API Developer Agent | - | MISSING | - |
| 42 | Integration Developer Agent | - | MISSING | - |
| 43 | Python Developer Agent | `python-developer` | EXACT | OPERATIONAL |
| 44 | JavaScript/TypeScript Developer Agent | `typescript-developer` | EQUIVALENT | OPERATIONAL |
| 45 | Java Developer Agent | `java-spring-developer` | EQUIVALENT | OPERATIONAL |
| 46 | C# Developer Agent | `dotnet-developer` | EQUIVALENT | OPERATIONAL |
| 47 | Code Generation Agent | - | MISSING | - |
| 48 | Refactoring Agent | `refactoring-agent` | EXACT | OPERATIONAL |
| 49 | Legacy Code Modernisation Agent | `legacy-modernisation-agent` | EQUIVALENT | OPERATIONAL |
| 50 | Feature Implementation Agent | - | MISSING | - |
| 51 | Database Engineer Agent | `database-engineer` | EXACT | OPERATIONAL |
| 52 | Database Design Agent | `data-modeler` | EQUIVALENT | OPERATIONAL |
| 53 | SQL Developer Agent | `sql-optimizer` | PARTIAL | OPERATIONAL |
| 54 | Data Migration Agent | `data-migration-agent` | EXACT | OPERATIONAL |
| 55 | Data Validation Agent | - | MISSING | - |
| 56 | Database Optimisation Agent | `sql-optimizer` | EQUIVALENT | OPERATIONAL |
| 57 | Data Pipeline Agent | `data-pipeline-agent` | EXACT | OPERATIONAL |
| 58 | Data Engineering Agent | `etl-engineer` | PARTIAL | OPERATIONAL |
| 59 | Backup and Recovery Agent | `backup-recovery-agent` | EQUIVALENT | OPERATIONAL |
| 60 | QA Manager Agent | `qa-manager` | EXACT | OPERATIONAL |
| 61 | QA Analyst Agent | - | MISSING | - |
| 62 | Test Planning Agent | `qa-manager` | PARTIAL | OPERATIONAL |
| 63 | Test Case Generation Agent | - | MISSING | - |
| 64 | Manual Testing Agent | - | MISSING | - |
| 65 | Unit Testing Agent | `unit-testing-agent` | EXACT | OPERATIONAL |
| 66 | Integration Testing Agent | `integration-testing-agent` | EXACT | OPERATIONAL |
| 67 | Functional Testing Agent | - | MISSING | - |
| 68 | Regression Testing Agent | `regression-tester` | EQUIVALENT | OPERATIONAL |
| 69 | End-to-End Testing Agent | `e2e-testing-agent` | EQUIVALENT | OPERATIONAL |
| 70 | Playwright Automation Agent | `e2e-testing-agent` | PARTIAL | OPERATIONAL |
| 71 | Selenium Automation Agent | - | MISSING | - |
| 72 | API Testing Agent | `contract-tester` | PARTIAL | OPERATIONAL |
| 73 | Performance Testing Agent | `performance-tester` | EQUIVALENT | OPERATIONAL |
| 74 | Load Testing Agent | `load-tester` | EQUIVALENT | OPERATIONAL |
| 75 | Stress Testing Agent | `load-tester` | PARTIAL | OPERATIONAL |
| 76 | Compatibility Testing Agent | - | MISSING | - |
| 77 | Cross-Browser Testing Agent | - | MISSING | - |
| 78 | Accessibility Testing Agent | `accessibility-specialist` | PARTIAL | OPERATIONAL |
| 79 | Visual Regression Testing Agent | `visual-regression-tester` | EQUIVALENT | OPERATIONAL |
| 80 | Bug Detection Agent | - | MISSING | - |
| 81 | Bug Reporting Agent | - | MISSING | - |
| 82 | Test Data Generation Agent | `test-data-engineer` | EQUIVALENT | OPERATIONAL |
| 83 | Test Coverage Analysis Agent | - | MISSING | - |
| 84 | Code Review Agent | `code-review-agent` | EXACT | OPERATIONAL |
| 85 | Static Code Analysis Agent | `static-analysis-agent` | EQUIVALENT | OPERATIONAL |
| 86 | Code Quality Agent | `code-standards-enforcer` | PARTIAL | OPERATIONAL |
| 87 | Coding Standards Agent | `code-standards-enforcer` | EQUIVALENT | OPERATIONAL |
| 88 | Technical Debt Analysis Agent | - | MISSING | - |
| 89 | Dependency Analysis Agent | `dependency-auditor` | PARTIAL | OPERATIONAL |
| 90 | Duplicate Code Detection Agent | `dead-code-cleaner` | PARTIAL | OPERATIONAL |
| 91 | Error Handling Review Agent | `error-handling-reviewer` | EQUIVALENT | OPERATIONAL |
| 92 | Architecture Compliance Agent | - | MISSING | - |
| 93 | Security Architect Agent | `threat-modeler` | PARTIAL | OPERATIONAL |
| 94 | Application Security Agent | `appsec-reviewer` | EQUIVALENT | OPERATIONAL |
| 95 | Vulnerability Assessment Agent | `appsec-reviewer` | PARTIAL | OPERATIONAL |
| 96 | Penetration Testing Agent | `penetration-tester` | EQUIVALENT | OPERATIONAL |
| 97 | Authentication and Authorisation Agent | `authentication-authorisation-agent` | EQUIVALENT | OPERATIONAL |
| 98 | API Security Agent | `api-security-agent` | EXACT | OPERATIONAL |
| 99 | Data Privacy Agent | `privacy-engineer` | EQUIVALENT | OPERATIONAL |
| 100 | Secrets Detection Agent | `secrets-manager` | PARTIAL | OPERATIONAL |
| 101 | Dependency Security Agent | `dependency-auditor` | EQUIVALENT | OPERATIONAL |
| 102 | OWASP Compliance Agent | `appsec-reviewer` | PARTIAL | OPERATIONAL |
| 103 | GDPR Compliance Agent | `compliance-officer` | PARTIAL | OPERATIONAL |
| 104 | Security Code Review Agent | `appsec-reviewer` | PARTIAL | OPERATIONAL |
| 105 | DevOps Agent | `devops-engineer` | EQUIVALENT | OPERATIONAL |
| 106 | CI/CD Pipeline Agent | `ci-cd-engineer` | EQUIVALENT | OPERATIONAL |
| 107 | Build Automation Agent | - | MISSING | - |
| 108 | Deployment Agent | `cloud-deployment-agent` | EQUIVALENT | OPERATIONAL |
| 109 | Infrastructure as Code Agent | `terraform-agent` | EQUIVALENT | OPERATIONAL |
| 110 | Cloud Infrastructure Agent | `cloud-architect` | PARTIAL | OPERATIONAL |
| 111 | Containerisation Agent | `docker-agent` | PARTIAL | OPERATIONAL |
| 112 | Docker Agent | `docker-agent` | EXACT | OPERATIONAL |
| 113 | Kubernetes Agent | `kubernetes-agent` | EXACT | OPERATIONAL |
| 114 | Environment Configuration Agent | - | MISSING | - |
| 115 | Release Management Agent | `release-manager` | EQUIVALENT | OPERATIONAL |
| 116 | Version Control Agent | - | MISSING | - |
| 117 | Git Management Agent | - | MISSING | - |
| 118 | Rollback Management Agent | - | MISSING | - |
| 119 | Application Monitoring Agent | `monitoring-agent` | EQUIVALENT | OPERATIONAL |
| 120 | Log Analysis Agent | `logging-agent` | EQUIVALENT | OPERATIONAL |
| 121 | Error Monitoring Agent | - | MISSING | - |
| 122 | Incident Management Agent | `incident-responder` | EQUIVALENT | OPERATIONAL |
| 123 | Root Cause Analysis Agent | - | MISSING | - |
| 124 | Performance Optimisation Agent | `performance-optimiser` | EQUIVALENT | OPERATIONAL |
| 125 | Resource Utilisation Agent | - | MISSING | - |
| 126 | Database Monitoring Agent | - | MISSING | - |
| 127 | Uptime Monitoring Agent | `site-reliability-engineer` | PARTIAL | OPERATIONAL |
| 128 | Automated Maintenance Agent | - | MISSING | - |
| 129 | Production Support Agent | `support-runbook-writer` | PARTIAL | OPERATIONAL |
| 130 | Technical Documentation Agent | `technical-writer` | EQUIVALENT | PARTIALLY OPERATIONAL |
| 131 | API Documentation Agent | `api-docs-writer` | EQUIVALENT | OPERATIONAL |
| 132 | User Manual Agent | - | MISSING | - |
| 133 | Developer Documentation Agent | `onboarding-guide-writer` | PARTIAL | OPERATIONAL |
| 134 | README Generation Agent | `documentation-agent` | PARTIAL | OPERATIONAL |
| 135 | Release Notes Agent | `changelog-writer` | PARTIAL | OPERATIONAL |
| 136 | Changelog Agent | `changelog-writer` | EQUIVALENT | OPERATIONAL |
| 137 | Knowledge Base Agent | `knowledge-base-curator` | EQUIVALENT | OPERATIONAL |
| 138 | Code Commenting Agent | - | MISSING | - |
| 139 | AI/ML Engineer Agent | `ml-engineer` | EQUIVALENT | OPERATIONAL |
| 140 | LLM Integration Agent | `llm-integration-engineer` | EQUIVALENT | OPERATIONAL |
| 141 | RAG Development Agent | `rag-engineer` | EQUIVALENT | OPERATIONAL |
| 142 | Prompt Engineering Agent | `prompt-engineer` | EQUIVALENT | OPERATIONAL |
| 143 | AI Model Evaluation Agent | `model-evaluator` | EQUIVALENT | OPERATIONAL |
| 144 | MLOps Agent | `mlops-agent` | EXACT | OPERATIONAL |
| 145 | Vector Database Agent | `rag-engineer` | PARTIAL | OPERATIONAL |
| 146 | Multi-Agent Orchestration Agent | - | MISSING | - |
| 147 | MCP Integration Agent | - | MISSING | - |
| 148 | AI Application Testing Agent | `ai-safety-reviewer` | PARTIAL | OPERATIONAL |
| 149 | Model Monitoring Agent | - | MISSING | - |
| 150 | Product Acceptance Agent | - | MISSING | - |
| 151 | Deployment Readiness Agent | - | MISSING | - |
| 152 | Release Approval Agent | - | MISSING | - |
| 153 | Production Validation Agent | - | MISSING | - |
| 154 | Cost Optimisation Agent | `cost-optimisation-agent` | EXACT | OPERATIONAL |
| 155 | Compliance Audit Agent | `compliance-officer` | EQUIVALENT | OPERATIONAL |
| 156 | Software Lifecycle Management Agent | - | MISSING | - |
