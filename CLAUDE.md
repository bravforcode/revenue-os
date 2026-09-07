# Project Context
<!-- lean-ctx -->
<!--BRAIN_SNAPSHOT_START-->
proj:menum|root:C:\Users\menum|search:hybrid|storage:queued-offline|date:2026-05-19?
pending:365?
recent:_Menum Dashboard|Session-Startup|Skill-Sourcestasks:# TODO | ## Milestone 1 | - [ ] Define shared types | - [ ] Implement state machine | - [ ] Implement cost governor | - [ ] Implement memory layers | - [ ] Implement intent router | ## Milestone 2?
tasks:# TODO | ## Milestone 1 | - [ ] Define shared types | - [ ] Implement state machine | - [ ] Implement cost governor | - [ ] Implement memory layers | - [ ] Implement intent router | ## Milestone 2?
tasks:# Autonomous Ecommerce Phase 1 Implementation Plan | ## âš ï¸ Pre-Implementation Risk Audit | ## Global Constraints | ### Task 1: PolicyRule model, enums, PolicyEngine core | - [ ] **Step 1: Write failing tests** â€” `tests/test_policy_engine.py` | - [ ] **Step 2: Run tests to verify they fail** | - [ ] **Step 3: Add enums** â€” append to `enums.py`. Also verify `IncidentSeverity` (pre-existing, imported elsewhere in this plan) includes a `HIGH` value â€” the circuit breaker in Step 5 needs a severity above MEDIUM to distinguish "one action was denied" from "autonomy just got force-disabled". If it doesn't exist yet, add it there as a purely additive change (do not renumber/rename existing members). | - [ ] **Step 4: Add models** â€” append to `models.py` (after `AttributionSummary`, before the section separator; follow existing style)?

<!--BRAIN_SNAPSHOT_END-->