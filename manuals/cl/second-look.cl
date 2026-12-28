CL 1
L second-look v1 -- Authored executable manual
-- @manual {"chapters":{"review":{"title":"Before the reply: evidence, one repair, and learning from real corrections"}},"clVersion":"1.1","id":"second-look","kind":"workflow","proofs":{"area":"second-look"},"schema":"neyvia.manual.v1","schemas":{"neyvia.second-look.contracts":"t1"},"tool_metadata":{"neyvia.second-look.contracts":{"mutability_class":"read"}}}
-- @proof {"checkedAt":["grant_agent.second_look.contracts.self_check"],"claim":"trivial passes","id":"second-look.trivial-passes","impact":["reply fidelity","bounded review"],"phase":"invariant"}
-- @proof {"checkedAt":["grant_agent.second_look.contracts.self_check"],"claim":"descriptive keyword passes","id":"second-look.descriptive-keyword-passes","impact":["reply fidelity","bounded review"],"phase":"invariant"}
-- @proof {"checkedAt":["grant_agent.second_look.contracts.self_check"],"claim":"question gated","id":"second-look.question-gated","impact":["reply fidelity","bounded review"],"phase":"invariant"}
-- @proof {"checkedAt":["grant_agent.second_look.contracts.self_check"],"claim":"plan gated","id":"second-look.plan-gated","impact":["reply fidelity","bounded review"],"phase":"invariant"}
-- @proof {"checkedAt":["grant_agent.second_look.contracts.self_check"],"claim":"offer to do work gated","id":"second-look.offer-to-do-work-gated","impact":["reply fidelity","bounded review"],"phase":"invariant"}
-- @proof {"checkedAt":["grant_agent.second_look.contracts.self_check"],"claim":"multipart gated","id":"second-look.multipart-gated","impact":["reply fidelity","bounded review"],"phase":"invariant"}
-- @proof {"checkedAt":["grant_agent.second_look.contracts.self_check"],"claim":"completion gated","id":"second-look.completion-gated","impact":["reply fidelity","bounded review"],"phase":"invariant"}
-- @proof {"checkedAt":["grant_agent.second_look.contracts.self_check"],"claim":"write is not working proof","id":"second-look.write-is-not-working-proof","impact":["reply fidelity","bounded review"],"phase":"invariant"}
-- @proof {"checkedAt":["grant_agent.second_look.contracts.self_check"],"claim":"write is not live proof","id":"second-look.write-is-not-live-proof","impact":["reply fidelity","bounded review"],"phase":"invariant"}
-- @proof {"checkedAt":["grant_agent.second_look.contracts.self_check"],"claim":"relevant success binds","id":"second-look.relevant-success-binds","impact":["reply fidelity","bounded review"],"phase":"invariant"}
-- @proof {"checkedAt":["grant_agent.second_look.contracts.self_check"],"claim":"failed check never binds","id":"second-look.failed-check-never-binds","impact":["reply fidelity","bounded review"],"phase":"invariant"}
-- @proof {"checkedAt":["grant_agent.second_look.contracts.self_check"],"claim":"unrelated success never binds","id":"second-look.unrelated-success-never-binds","impact":["reply fidelity","bounded review"],"phase":"invariant"}
-- @proof {"checkedAt":["grant_agent.second_look.contracts.self_check"],"claim":"syntax not runtime proof","id":"second-look.syntax-not-runtime-proof","impact":["reply fidelity","bounded review"],"phase":"invariant"}
-- @proof {"checkedAt":["grant_agent.second_look.contracts.self_check"],"claim":"all named artifacts bound","id":"second-look.all-named-artifacts-bound","impact":["reply fidelity","bounded review"],"phase":"invariant"}
-- @proof {"checkedAt":["grant_agent.second_look.contracts.self_check"],"claim":"later edit invalidates old check","id":"second-look.later-edit-invalidates-old-check","impact":["reply fidelity","bounded review"],"phase":"invariant"}
-- @proof {"checkedAt":["grant_agent.second_look.contracts.self_check"],"claim":"absolute artifact path binds","id":"second-look.absolute-artifact-path-binds","impact":["reply fidelity","bounded review"],"phase":"invariant"}
-- @proof {"checkedAt":["grant_agent.second_look.contracts.self_check"],"claim":"unknown history is not failure","id":"second-look.unknown-history-is-not-failure","impact":["reply fidelity","bounded review"],"phase":"invariant"}
-- @proof {"checkedAt":["grant_agent.second_look.contracts.self_check"],"claim":"negative claim not flagged","id":"second-look.negative-claim-not-flagged","impact":["reply fidelity","bounded review"],"phase":"invariant"}
-- @proof {"checkedAt":["grant_agent.second_look.contracts.self_check"],"claim":"live adjective not deployment claim","id":"second-look.live-adjective-not-deployment-claim","impact":["reply fidelity","bounded review"],"phase":"invariant"}
-- @proof {"checkedAt":["grant_agent.second_look.contracts.self_check"],"claim":"future work not completion claim","id":"second-look.future-work-not-completion-claim","impact":["reply fidelity","bounded review"],"phase":"invariant"}
-- @proof {"checkedAt":["grant_agent.second_look.contracts.self_check"],"claim":"descriptive analogy not working claim","id":"second-look.descriptive-analogy-not-working-claim","impact":["reply fidelity","bounded review"],"phase":"invariant"}
-- @proof {"checkedAt":["grant_agent.second_look.contracts.self_check"],"claim":"ready compound not completion claim","id":"second-look.ready-compound-not-completion-claim","impact":["reply fidelity","bounded review"],"phase":"invariant"}
-- @proof {"checkedAt":["grant_agent.second_look.contracts.self_check"],"claim":"quoted slogan not runtime claim","id":"second-look.quoted-slogan-not-runtime-claim","impact":["reply fidelity","bounded review"],"phase":"invariant"}
-- @proof {"checkedAt":["grant_agent.second_look.contracts.self_check"],"claim":"polish passes not passed checks","id":"second-look.polish-passes-not-passed-checks","impact":["reply fidelity","bounded review"],"phase":"invariant"}
-- @proof {"checkedAt":["grant_agent.second_look.contracts.self_check"],"claim":"future proof procedure not result","id":"second-look.future-proof-procedure-not-result","impact":["reply fidelity","bounded review"],"phase":"invariant"}
-- @proof {"checkedAt":["grant_agent.second_look.contracts.self_check"],"claim":"source inspection receipt binds","id":"second-look.source-inspection-receipt-binds","impact":["reply fidelity","bounded review"],"phase":"invariant"}
-- @proof {"checkedAt":["grant_agent.second_look.contracts.self_check"],"claim":"working noun does not change write kind","id":"second-look.working-noun-does-not-change-write-kind","impact":["reply fidelity","bounded review"],"phase":"invariant"}
-- @proof {"checkedAt":["grant_agent.second_look.contracts.self_check"],"claim":"native display command recovered","id":"second-look.native-display-command-recovered","impact":["reply fidelity","bounded review"],"phase":"invariant"}
-- @proof {"checkedAt":["grant_agent.second_look.contracts.self_check"],"claim":"typed nested exit recovered","id":"second-look.typed-nested-exit-recovered","impact":["reply fidelity","bounded review"],"phase":"invariant"}
-- @proof {"checkedAt":["grant_agent.second_look.contracts.self_check"],"claim":"boolean exit never success","id":"second-look.boolean-exit-never-success","impact":["reply fidelity","bounded review"],"phase":"invariant"}
-- @proof {"checkedAt":["grant_agent.second_look.contracts.self_check"],"claim":"conflicting artifact path rejected","id":"second-look.conflicting-artifact-path-rejected","impact":["reply fidelity","bounded review"],"phase":"invariant"}
-- @proof {"checkedAt":["grant_agent.second_look.contracts.self_check"],"claim":"constructed artifact path supported","id":"second-look.constructed-artifact-path-supported","impact":["reply fidelity","bounded review"],"phase":"invariant"}
-- @proof {"checkedAt":["grant_agent.second_look.contracts.self_check"],"claim":"exact source span after typography","id":"second-look.exact-source-span-after-typography","impact":["reply fidelity","bounded review"],"phase":"invariant"}
-- @proof {"checkedAt":["grant_agent.second_look.contracts.self_check"],"claim":"invented quote rejected","id":"second-look.invented-quote-rejected","impact":["reply fidelity","bounded review"],"phase":"invariant"}
-- @proof {"checkedAt":["grant_agent.second_look.contracts.self_check"],"claim":"receipt hash bound","id":"second-look.receipt-hash-bound","impact":["reply fidelity","bounded review"],"phase":"invariant"}
-- @proof {"checkedAt":["grant_agent.second_look.contracts.self_check"],"claim":"nested feedback metadata recognized","id":"second-look.nested-feedback-metadata-recognized","impact":["reply fidelity","bounded review"],"phase":"invariant"}
-- @proof {"checkedAt":["grant_agent.second_look.contracts.self_check"],"claim":"flat feedback metadata recognized","id":"second-look.flat-feedback-metadata-recognized","impact":["reply fidelity","bounded review"],"phase":"invariant"}
-- @proof {"checkedAt":["grant_agent.second_look.contracts.self_check"],"claim":"body feedback example not imported","id":"second-look.body-feedback-example-not-imported","impact":["reply fidelity","bounded review"],"phase":"invariant"}
-- @proof {"checkedAt":["grant_agent.second_look.contracts.self_check"],"claim":"agent brief rejected","id":"second-look.agent-brief-rejected","impact":["reply fidelity","bounded review"],"phase":"invariant"}
-- @proof {"checkedAt":["grant_agent.second_look.contracts.self_check"],"claim":"toolsearch prompt rejected","id":"second-look.toolsearch-prompt-rejected","impact":["reply fidelity","bounded review"],"phase":"invariant"}
-- @proof {"checkedAt":["grant_agent.second_look.contracts.self_check"],"claim":"natural delegation request kept","id":"second-look.natural-delegation-request-kept","impact":["reply fidelity","bounded review"],"phase":"invariant"}
-- @proof {"checkedAt":["grant_agent.second_look.contracts.self_check"],"claim":"split uses local midnight","id":"second-look.split-uses-local-midnight","impact":["reply fidelity","bounded review"],"phase":"invariant"}
-- @proof {"checkedAt":["grant_agent.second_look.contracts.self_check"],"claim":"undated data cannot train","id":"second-look.undated-data-cannot-train","impact":["reply fidelity","bounded review"],"phase":"invariant"}
-- @proof {"checkedAt":["grant_agent.second_look.contracts.self_check"],"claim":"evidence continuation","id":"second-look.evidence-continuation","impact":["reply fidelity","bounded review"],"phase":"invariant"}
-- @proof {"checkedAt":["grant_agent.second_look.contracts.self_check"],"claim":"tool stop has no final","id":"second-look.tool-stop-has-no-final","impact":["reply fidelity","bounded review"],"phase":"invariant"}
-- @proof {"checkedAt":["grant_agent.second_look.contracts.self_check"],"claim":"tool stop coached","id":"second-look.tool-stop-coached","impact":["reply fidelity","bounded review"],"phase":"invariant"}
-- @proof {"checkedAt":["grant_agent.second_look.contracts.self_check"],"claim":"failed edit coached with actual error","id":"second-look.failed-edit-coached-with-actual-error","impact":["reply fidelity","bounded review"],"phase":"invariant"}
-- @proof {"checkedAt":["grant_agent.second_look.contracts.self_check"],"claim":"one observation not promoted","id":"second-look.one-observation-not-promoted","impact":["reply fidelity","bounded review"],"phase":"invariant"}
-- @proof {"checkedAt":["grant_agent.second_look.contracts.self_check"],"claim":"two observations promoted","id":"second-look.two-observations-promoted","impact":["reply fidelity","bounded review"],"phase":"invariant"}
-- @proof {"checkedAt":["grant_agent.second_look.contracts.self_check"],"claim":"prediction never promoted","id":"second-look.prediction-never-promoted","impact":["reply fidelity","bounded review"],"phase":"invariant"}
-- @proof {"checkedAt":["grant_agent.second_look.contracts.self_check"],"claim":"repair not false alarm","id":"second-look.repair-not-false-alarm","impact":["reply fidelity","bounded review"],"phase":"invariant"}
-- @proof {"checkedAt":["grant_agent.second_look.contracts.self_check"],"claim":"graded once","id":"second-look.graded-once","impact":["reply fidelity","bounded review"],"phase":"invariant"}
-- @proof {"checkedAt":["grant_agent.second_look.contracts.self_check"],"claim":"duplicate grade rejected","id":"second-look.duplicate-grade-rejected","impact":["reply fidelity","bounded review"],"phase":"invariant"}
-- @proof {"checkedAt":["grant_agent.second_look.contracts.self_check"],"claim":"latest grade never falls back to old","id":"second-look.latest-grade-never-falls-back-to-old","impact":["reply fidelity","bounded review"],"phase":"invariant"}
-- @proof {"checkedAt":["grant_agent.second_look.contracts.self_check"],"claim":"off persisted","id":"second-look.off-persisted","impact":["reply fidelity","bounded review"],"phase":"invariant"}
-- @proof {"checkedAt":["grant_agent.second_look.contracts.self_check"],"claim":"off retires pending grades","id":"second-look.off-retires-pending-grades","impact":["reply fidelity","bounded review"],"phase":"invariant"}
-- @proof {"checkedAt":["grant_agent.second_look.contracts.self_check"],"claim":"off stream passes unchanged","id":"second-look.off-stream-passes-unchanged","impact":["reply fidelity","bounded review"],"phase":"invariant"}
-- @proof {"checkedAt":["grant_agent.second_look.contracts.self_check"],"claim":"draft held","id":"second-look.draft-held","impact":["reply fidelity","bounded review"],"phase":"invariant"}
-- @proof {"checkedAt":["grant_agent.second_look.contracts.self_check"],"claim":"text delta held","id":"second-look.text-delta-held","impact":["reply fidelity","bounded review"],"phase":"invariant"}
-- @proof {"checkedAt":["grant_agent.second_look.contracts.self_check"],"claim":"terminal held for review","id":"second-look.terminal-held-for-review","impact":["reply fidelity","bounded review"],"phase":"invariant"}
-- @proof {"checkedAt":["grant_agent.second_look.contracts.self_check"],"claim":"second finish cannot continue","id":"second-look.second-finish-cannot-continue","impact":["reply fidelity","bounded review"],"phase":"invariant"}
-- @proof {"checkedAt":["grant_agent.second_look.contracts.self_check"],"claim":"broker one round guard","id":"second-look.broker-one-round-guard","impact":["reply fidelity","bounded review"],"phase":"invariant"}
-- @proof {"checkedAt":["grant_agent.second_look.contracts.self_check"],"claim":"stop one round atomic","id":"second-look.stop-one-round-atomic","impact":["reply fidelity","bounded review"],"phase":"invariant"}
-- @proof {"checkedAt":["grant_agent.second_look.contracts.self_check"],"claim":"coach before second look","id":"second-look.coach-before-second-look","impact":["reply fidelity","bounded review"],"phase":"invariant"}
T t1 json:"{\"type\":\"object\",\"properties\":{},\"additionalProperties\":false}"
T t2 json:"{\"type\":\"object\",\"properties\":{}}"
T t3{passed:bool count:int contracts:json:"{\"type\":\"object\"}" ..}
L second-look.review v1 -- Before the reply: evidence, one repair, and learning from real corrections
-- @record {"chapter":"review","data":{"args":{},"inputs":{"$cl_type":"t2"},"shape":{"$cl_type":"t3"},"tool":"neyvia.second-look.contracts"},"key":"mechanism","section":"state"}
S second-look.mechanism:{passed:bool count:int contracts:json:"{\"type\":\"object\"}" ..}=neyvia.second-look.contracts()
-- @record {"chapter":"review","data":{"effect":"Execute the mechanism invariants","pre":"Local disposable state; no model or transcript reads","returns":{"$cl_type":"t3"},"reversible":true,"schema":"neyvia.second-look.contracts","tool":"neyvia.second-look.contracts"},"key":"inspect","section":"actions"}
A neyvia.second-look.contracts() -> {passed:bool count:int contracts:json:"{\"type\":\"object\"}" ..} ! -- Execute the mechanism invariants
C neyvia.second-look.contracts broker_one_round_guard:neyvia.second-look.contracts() .contracts.broker_one_round_guard == true
-- @record {"chapter":"review","data":{"args":{},"expect":{"op":"eq","path":"contracts.trivial_passes","value":true},"tool":"neyvia.second-look.contracts"},"key":"trivial_passes","section":"checks"}
C neyvia.second-look.contracts trivial_passes:neyvia.second-look.contracts() .contracts.trivial_passes == true
-- @record {"chapter":"review","data":{"args":{},"expect":{"op":"eq","path":"contracts.descriptive_keyword_passes","value":true},"tool":"neyvia.second-look.contracts"},"key":"descriptive_keyword_passes","section":"checks"}
C neyvia.second-look.contracts descriptive_keyword_passes:neyvia.second-look.contracts() .contracts.descriptive_keyword_passes == true
-- @record {"chapter":"review","data":{"args":{},"expect":{"op":"eq","path":"contracts.question_gated","value":true},"tool":"neyvia.second-look.contracts"},"key":"question_gated","section":"checks"}
C neyvia.second-look.contracts question_gated:neyvia.second-look.contracts() .contracts.question_gated == true
-- @record {"chapter":"review","data":{"args":{},"expect":{"op":"eq","path":"contracts.plan_gated","value":true},"tool":"neyvia.second-look.contracts"},"key":"plan_gated","section":"checks"}
C neyvia.second-look.contracts plan_gated:neyvia.second-look.contracts() .contracts.plan_gated == true
-- @record {"chapter":"review","data":{"args":{},"expect":{"op":"eq","path":"contracts.offer_to_do_work_gated","value":true},"tool":"neyvia.second-look.contracts"},"key":"offer_to_do_work_gated","section":"checks"}
C neyvia.second-look.contracts offer_to_do_work_gated:neyvia.second-look.contracts() .contracts.offer_to_do_work_gated == true
-- @record {"chapter":"review","data":{"args":{},"expect":{"op":"eq","path":"contracts.multipart_gated","value":true},"tool":"neyvia.second-look.contracts"},"key":"multipart_gated","section":"checks"}
C neyvia.second-look.contracts multipart_gated:neyvia.second-look.contracts() .contracts.multipart_gated == true
-- @record {"chapter":"review","data":{"args":{},"expect":{"op":"eq","path":"contracts.completion_gated","value":true},"tool":"neyvia.second-look.contracts"},"key":"completion_gated","section":"checks"}
C neyvia.second-look.contracts completion_gated:neyvia.second-look.contracts() .contracts.completion_gated == true
-- @record {"chapter":"review","data":{"args":{},"expect":{"op":"eq","path":"contracts.write_is_not_working_proof","value":true},"tool":"neyvia.second-look.contracts"},"key":"write_is_not_working_proof","section":"checks"}
C neyvia.second-look.contracts write_is_not_working_proof:neyvia.second-look.contracts() .contracts.write_is_not_working_proof == true
-- @record {"chapter":"review","data":{"args":{},"expect":{"op":"eq","path":"contracts.write_is_not_live_proof","value":true},"tool":"neyvia.second-look.contracts"},"key":"write_is_not_live_proof","section":"checks"}
C neyvia.second-look.contracts write_is_not_live_proof:neyvia.second-look.contracts() .contracts.write_is_not_live_proof == true
-- @record {"chapter":"review","data":{"args":{},"expect":{"op":"eq","path":"contracts.relevant_success_binds","value":true},"tool":"neyvia.second-look.contracts"},"key":"relevant_success_binds","section":"checks"}
C neyvia.second-look.contracts relevant_success_binds:neyvia.second-look.contracts() .contracts.relevant_success_binds == true
-- @record {"chapter":"review","data":{"args":{},"expect":{"op":"eq","path":"contracts.failed_check_never_binds","value":true},"tool":"neyvia.second-look.contracts"},"key":"failed_check_never_binds","section":"checks"}
C neyvia.second-look.contracts failed_check_never_binds:neyvia.second-look.contracts() .contracts.failed_check_never_binds == true
-- @record {"chapter":"review","data":{"args":{},"expect":{"op":"eq","path":"contracts.unrelated_success_never_binds","value":true},"tool":"neyvia.second-look.contracts"},"key":"unrelated_success_never_binds","section":"checks"}
C neyvia.second-look.contracts unrelated_success_never_binds:neyvia.second-look.contracts() .contracts.unrelated_success_never_binds == true
-- @record {"chapter":"review","data":{"args":{},"expect":{"op":"eq","path":"contracts.syntax_not_runtime_proof","value":true},"tool":"neyvia.second-look.contracts"},"key":"syntax_not_runtime_proof","section":"checks"}
C neyvia.second-look.contracts syntax_not_runtime_proof:neyvia.second-look.contracts() .contracts.syntax_not_runtime_proof == true
-- @record {"chapter":"review","data":{"args":{},"expect":{"op":"eq","path":"contracts.all_named_artifacts_bound","value":true},"tool":"neyvia.second-look.contracts"},"key":"all_named_artifacts_bound","section":"checks"}
C neyvia.second-look.contracts all_named_artifacts_bound:neyvia.second-look.contracts() .contracts.all_named_artifacts_bound == true
-- @record {"chapter":"review","data":{"args":{},"expect":{"op":"eq","path":"contracts.later_edit_invalidates_old_check","value":true},"tool":"neyvia.second-look.contracts"},"key":"later_edit_invalidates_old_check","section":"checks"}
C neyvia.second-look.contracts later_edit_invalidates_old_check:neyvia.second-look.contracts() .contracts.later_edit_invalidates_old_check == true
-- @record {"chapter":"review","data":{"args":{},"expect":{"op":"eq","path":"contracts.absolute_artifact_path_binds","value":true},"tool":"neyvia.second-look.contracts"},"key":"absolute_artifact_path_binds","section":"checks"}
C neyvia.second-look.contracts absolute_artifact_path_binds:neyvia.second-look.contracts() .contracts.absolute_artifact_path_binds == true
-- @record {"chapter":"review","data":{"args":{},"expect":{"op":"eq","path":"contracts.unknown_history_is_not_failure","value":true},"tool":"neyvia.second-look.contracts"},"key":"unknown_history_is_not_failure","section":"checks"}
C neyvia.second-look.contracts unknown_history_is_not_failure:neyvia.second-look.contracts() .contracts.unknown_history_is_not_failure == true
-- @record {"chapter":"review","data":{"args":{},"expect":{"op":"eq","path":"contracts.negative_claim_not_flagged","value":true},"tool":"neyvia.second-look.contracts"},"key":"negative_claim_not_flagged","section":"checks"}
C neyvia.second-look.contracts negative_claim_not_flagged:neyvia.second-look.contracts() .contracts.negative_claim_not_flagged == true
-- @record {"chapter":"review","data":{"args":{},"expect":{"op":"eq","path":"contracts.live_adjective_not_deployment_claim","value":true},"tool":"neyvia.second-look.contracts"},"key":"live_adjective_not_deployment_claim","section":"checks"}
C neyvia.second-look.contracts live_adjective_not_deployment_claim:neyvia.second-look.contracts() .contracts.live_adjective_not_deployment_claim == true
-- @record {"chapter":"review","data":{"args":{},"expect":{"op":"eq","path":"contracts.future_work_not_completion_claim","value":true},"tool":"neyvia.second-look.contracts"},"key":"future_work_not_completion_claim","section":"checks"}
C neyvia.second-look.contracts future_work_not_completion_claim:neyvia.second-look.contracts() .contracts.future_work_not_completion_claim == true
-- @record {"chapter":"review","data":{"args":{},"expect":{"op":"eq","path":"contracts.descriptive_analogy_not_working_claim","value":true},"tool":"neyvia.second-look.contracts"},"key":"descriptive_analogy_not_working_claim","section":"checks"}
C neyvia.second-look.contracts descriptive_analogy_not_working_claim:neyvia.second-look.contracts() .contracts.descriptive_analogy_not_working_claim == true
-- @record {"chapter":"review","data":{"args":{},"expect":{"op":"eq","path":"contracts.ready_compound_not_completion_claim","value":true},"tool":"neyvia.second-look.contracts"},"key":"ready_compound_not_completion_claim","section":"checks"}
C neyvia.second-look.contracts ready_compound_not_completion_claim:neyvia.second-look.contracts() .contracts.ready_compound_not_completion_claim == true
-- @record {"chapter":"review","data":{"args":{},"expect":{"op":"eq","path":"contracts.quoted_slogan_not_runtime_claim","value":true},"tool":"neyvia.second-look.contracts"},"key":"quoted_slogan_not_runtime_claim","section":"checks"}
C neyvia.second-look.contracts quoted_slogan_not_runtime_claim:neyvia.second-look.contracts() .contracts.quoted_slogan_not_runtime_claim == true
-- @record {"chapter":"review","data":{"args":{},"expect":{"op":"eq","path":"contracts.polish_passes_not_passed_checks","value":true},"tool":"neyvia.second-look.contracts"},"key":"polish_passes_not_passed_checks","section":"checks"}
C neyvia.second-look.contracts polish_passes_not_passed_checks:neyvia.second-look.contracts() .contracts.polish_passes_not_passed_checks == true
-- @record {"chapter":"review","data":{"args":{},"expect":{"op":"eq","path":"contracts.future_proof_procedure_not_result","value":true},"tool":"neyvia.second-look.contracts"},"key":"future_proof_procedure_not_result","section":"checks"}
C neyvia.second-look.contracts future_proof_procedure_not_result:neyvia.second-look.contracts() .contracts.future_proof_procedure_not_result == true
-- @record {"chapter":"review","data":{"args":{},"expect":{"op":"eq","path":"contracts.source_inspection_receipt_binds","value":true},"tool":"neyvia.second-look.contracts"},"key":"source_inspection_receipt_binds","section":"checks"}
C neyvia.second-look.contracts source_inspection_receipt_binds:neyvia.second-look.contracts() .contracts.source_inspection_receipt_binds == true
-- @record {"chapter":"review","data":{"args":{},"expect":{"op":"eq","path":"contracts.working_noun_does_not_change_write_kind","value":true},"tool":"neyvia.second-look.contracts"},"key":"working_noun_does_not_change_write_kind","section":"checks"}
C neyvia.second-look.contracts working_noun_does_not_change_write_kind:neyvia.second-look.contracts() .contracts.working_noun_does_not_change_write_kind == true
-- @record {"chapter":"review","data":{"args":{},"expect":{"op":"eq","path":"contracts.native_display_command_recovered","value":true},"tool":"neyvia.second-look.contracts"},"key":"native_display_command_recovered","section":"checks"}
C neyvia.second-look.contracts native_display_command_recovered:neyvia.second-look.contracts() .contracts.native_display_command_recovered == true
-- @record {"chapter":"review","data":{"args":{},"expect":{"op":"eq","path":"contracts.typed_nested_exit_recovered","value":true},"tool":"neyvia.second-look.contracts"},"key":"typed_nested_exit_recovered","section":"checks"}
C neyvia.second-look.contracts typed_nested_exit_recovered:neyvia.second-look.contracts() .contracts.typed_nested_exit_recovered == true
-- @record {"chapter":"review","data":{"args":{},"expect":{"op":"eq","path":"contracts.boolean_exit_never_success","value":true},"tool":"neyvia.second-look.contracts"},"key":"boolean_exit_never_success","section":"checks"}
C neyvia.second-look.contracts boolean_exit_never_success:neyvia.second-look.contracts() .contracts.boolean_exit_never_success == true
-- @record {"chapter":"review","data":{"args":{},"expect":{"op":"eq","path":"contracts.conflicting_artifact_path_rejected","value":true},"tool":"neyvia.second-look.contracts"},"key":"conflicting_artifact_path_rejected","section":"checks"}
C neyvia.second-look.contracts conflicting_artifact_path_rejected:neyvia.second-look.contracts() .contracts.conflicting_artifact_path_rejected == true
-- @record {"chapter":"review","data":{"args":{},"expect":{"op":"eq","path":"contracts.constructed_artifact_path_supported","value":true},"tool":"neyvia.second-look.contracts"},"key":"constructed_artifact_path_supported","section":"checks"}
C neyvia.second-look.contracts constructed_artifact_path_supported:neyvia.second-look.contracts() .contracts.constructed_artifact_path_supported == true
-- @record {"chapter":"review","data":{"args":{},"expect":{"op":"eq","path":"contracts.exact_source_span_after_typography","value":true},"tool":"neyvia.second-look.contracts"},"key":"exact_source_span_after_typography","section":"checks"}
C neyvia.second-look.contracts exact_source_span_after_typography:neyvia.second-look.contracts() .contracts.exact_source_span_after_typography == true
-- @record {"chapter":"review","data":{"args":{},"expect":{"op":"eq","path":"contracts.invented_quote_rejected","value":true},"tool":"neyvia.second-look.contracts"},"key":"invented_quote_rejected","section":"checks"}
C neyvia.second-look.contracts invented_quote_rejected:neyvia.second-look.contracts() .contracts.invented_quote_rejected == true
-- @record {"chapter":"review","data":{"args":{},"expect":{"op":"eq","path":"contracts.receipt_hash_bound","value":true},"tool":"neyvia.second-look.contracts"},"key":"receipt_hash_bound","section":"checks"}
C neyvia.second-look.contracts receipt_hash_bound:neyvia.second-look.contracts() .contracts.receipt_hash_bound == true
-- @record {"chapter":"review","data":{"args":{},"expect":{"op":"eq","path":"contracts.nested_feedback_metadata_recognized","value":true},"tool":"neyvia.second-look.contracts"},"key":"nested_feedback_metadata_recognized","section":"checks"}
C neyvia.second-look.contracts nested_feedback_metadata_recognized:neyvia.second-look.contracts() .contracts.nested_feedback_metadata_recognized == true
-- @record {"chapter":"review","data":{"args":{},"expect":{"op":"eq","path":"contracts.flat_feedback_metadata_recognized","value":true},"tool":"neyvia.second-look.contracts"},"key":"flat_feedback_metadata_recognized","section":"checks"}
C neyvia.second-look.contracts flat_feedback_metadata_recognized:neyvia.second-look.contracts() .contracts.flat_feedback_metadata_recognized == true
-- @record {"chapter":"review","data":{"args":{},"expect":{"op":"eq","path":"contracts.body_feedback_example_not_imported","value":true},"tool":"neyvia.second-look.contracts"},"key":"body_feedback_example_not_imported","section":"checks"}
C neyvia.second-look.contracts body_feedback_example_not_imported:neyvia.second-look.contracts() .contracts.body_feedback_example_not_imported == true
-- @record {"chapter":"review","data":{"args":{},"expect":{"op":"eq","path":"contracts.agent_brief_rejected","value":true},"tool":"neyvia.second-look.contracts"},"key":"agent_brief_rejected","section":"checks"}
C neyvia.second-look.contracts agent_brief_rejected:neyvia.second-look.contracts() .contracts.agent_brief_rejected == true
-- @record {"chapter":"review","data":{"args":{},"expect":{"op":"eq","path":"contracts.toolsearch_prompt_rejected","value":true},"tool":"neyvia.second-look.contracts"},"key":"toolsearch_prompt_rejected","section":"checks"}
C neyvia.second-look.contracts toolsearch_prompt_rejected:neyvia.second-look.contracts() .contracts.toolsearch_prompt_rejected == true
-- @record {"chapter":"review","data":{"args":{},"expect":{"op":"eq","path":"contracts.natural_delegation_request_kept","value":true},"tool":"neyvia.second-look.contracts"},"key":"natural_delegation_request_kept","section":"checks"}
C neyvia.second-look.contracts natural_delegation_request_kept:neyvia.second-look.contracts() .contracts.natural_delegation_request_kept == true
-- @record {"chapter":"review","data":{"args":{},"expect":{"op":"eq","path":"contracts.split_uses_local_midnight","value":true},"tool":"neyvia.second-look.contracts"},"key":"split_uses_local_midnight","section":"checks"}
C neyvia.second-look.contracts split_uses_local_midnight:neyvia.second-look.contracts() .contracts.split_uses_local_midnight == true
-- @record {"chapter":"review","data":{"args":{},"expect":{"op":"eq","path":"contracts.undated_data_cannot_train","value":true},"tool":"neyvia.second-look.contracts"},"key":"undated_data_cannot_train","section":"checks"}
C neyvia.second-look.contracts undated_data_cannot_train:neyvia.second-look.contracts() .contracts.undated_data_cannot_train == true
-- @record {"chapter":"review","data":{"args":{},"expect":{"op":"eq","path":"contracts.evidence_continuation","value":true},"tool":"neyvia.second-look.contracts"},"key":"evidence_continuation","section":"checks"}
C neyvia.second-look.contracts evidence_continuation:neyvia.second-look.contracts() .contracts.evidence_continuation == true
-- @record {"chapter":"review","data":{"args":{},"expect":{"op":"eq","path":"contracts.tool_stop_has_no_final","value":true},"tool":"neyvia.second-look.contracts"},"key":"tool_stop_has_no_final","section":"checks"}
C neyvia.second-look.contracts tool_stop_has_no_final:neyvia.second-look.contracts() .contracts.tool_stop_has_no_final == true
-- @record {"chapter":"review","data":{"args":{},"expect":{"op":"eq","path":"contracts.tool_stop_coached","value":true},"tool":"neyvia.second-look.contracts"},"key":"tool_stop_coached","section":"checks"}
C neyvia.second-look.contracts tool_stop_coached:neyvia.second-look.contracts() .contracts.tool_stop_coached == true
-- @record {"chapter":"review","data":{"args":{},"expect":{"op":"eq","path":"contracts.failed_edit_coached_with_actual_error","value":true},"tool":"neyvia.second-look.contracts"},"key":"failed_edit_coached_with_actual_error","section":"checks"}
C neyvia.second-look.contracts failed_edit_coached_with_actual_error:neyvia.second-look.contracts() .contracts.failed_edit_coached_with_actual_error == true
-- @record {"chapter":"review","data":{"args":{},"expect":{"op":"eq","path":"contracts.one_observation_not_promoted","value":true},"tool":"neyvia.second-look.contracts"},"key":"one_observation_not_promoted","section":"checks"}
C neyvia.second-look.contracts one_observation_not_promoted:neyvia.second-look.contracts() .contracts.one_observation_not_promoted == true
-- @record {"chapter":"review","data":{"args":{},"expect":{"op":"eq","path":"contracts.two_observations_promoted","value":true},"tool":"neyvia.second-look.contracts"},"key":"two_observations_promoted","section":"checks"}
C neyvia.second-look.contracts two_observations_promoted:neyvia.second-look.contracts() .contracts.two_observations_promoted == true
-- @record {"chapter":"review","data":{"args":{},"expect":{"op":"eq","path":"contracts.prediction_never_promoted","value":true},"tool":"neyvia.second-look.contracts"},"key":"prediction_never_promoted","section":"checks"}
C neyvia.second-look.contracts prediction_never_promoted:neyvia.second-look.contracts() .contracts.prediction_never_promoted == true
-- @record {"chapter":"review","data":{"args":{},"expect":{"op":"eq","path":"contracts.repair_not_false_alarm","value":true},"tool":"neyvia.second-look.contracts"},"key":"repair_not_false_alarm","section":"checks"}
C neyvia.second-look.contracts repair_not_false_alarm:neyvia.second-look.contracts() .contracts.repair_not_false_alarm == true
-- @record {"chapter":"review","data":{"args":{},"expect":{"op":"eq","path":"contracts.graded_once","value":true},"tool":"neyvia.second-look.contracts"},"key":"graded_once","section":"checks"}
C neyvia.second-look.contracts graded_once:neyvia.second-look.contracts() .contracts.graded_once == true
-- @record {"chapter":"review","data":{"args":{},"expect":{"op":"eq","path":"contracts.duplicate_grade_rejected","value":true},"tool":"neyvia.second-look.contracts"},"key":"duplicate_grade_rejected","section":"checks"}
C neyvia.second-look.contracts duplicate_grade_rejected:neyvia.second-look.contracts() .contracts.duplicate_grade_rejected == true
-- @record {"chapter":"review","data":{"args":{},"expect":{"op":"eq","path":"contracts.latest_grade_never_falls_back_to_old","value":true},"tool":"neyvia.second-look.contracts"},"key":"latest_grade_never_falls_back_to_old","section":"checks"}
C neyvia.second-look.contracts latest_grade_never_falls_back_to_old:neyvia.second-look.contracts() .contracts.latest_grade_never_falls_back_to_old == true
-- @record {"chapter":"review","data":{"args":{},"expect":{"op":"eq","path":"contracts.off_persisted","value":true},"tool":"neyvia.second-look.contracts"},"key":"off_persisted","section":"checks"}
C neyvia.second-look.contracts off_persisted:neyvia.second-look.contracts() .contracts.off_persisted == true
-- @record {"chapter":"review","data":{"args":{},"expect":{"op":"eq","path":"contracts.off_retires_pending_grades","value":true},"tool":"neyvia.second-look.contracts"},"key":"off_retires_pending_grades","section":"checks"}
C neyvia.second-look.contracts off_retires_pending_grades:neyvia.second-look.contracts() .contracts.off_retires_pending_grades == true
-- @record {"chapter":"review","data":{"args":{},"expect":{"op":"eq","path":"contracts.off_stream_passes_unchanged","value":true},"tool":"neyvia.second-look.contracts"},"key":"off_stream_passes_unchanged","section":"checks"}
C neyvia.second-look.contracts off_stream_passes_unchanged:neyvia.second-look.contracts() .contracts.off_stream_passes_unchanged == true
-- @record {"chapter":"review","data":{"args":{},"expect":{"op":"eq","path":"contracts.draft_held","value":true},"tool":"neyvia.second-look.contracts"},"key":"draft_held","section":"checks"}
C neyvia.second-look.contracts draft_held:neyvia.second-look.contracts() .contracts.draft_held == true
-- @record {"chapter":"review","data":{"args":{},"expect":{"op":"eq","path":"contracts.text_delta_held","value":true},"tool":"neyvia.second-look.contracts"},"key":"text_delta_held","section":"checks"}
C neyvia.second-look.contracts text_delta_held:neyvia.second-look.contracts() .contracts.text_delta_held == true
-- @record {"chapter":"review","data":{"args":{},"expect":{"op":"eq","path":"contracts.terminal_held_for_review","value":true},"tool":"neyvia.second-look.contracts"},"key":"terminal_held_for_review","section":"checks"}
C neyvia.second-look.contracts terminal_held_for_review:neyvia.second-look.contracts() .contracts.terminal_held_for_review == true
-- @record {"chapter":"review","data":{"args":{},"expect":{"op":"eq","path":"contracts.second_finish_cannot_continue","value":true},"tool":"neyvia.second-look.contracts"},"key":"second_finish_cannot_continue","section":"checks"}
C neyvia.second-look.contracts second_finish_cannot_continue:neyvia.second-look.contracts() .contracts.second_finish_cannot_continue == true
-- @record {"chapter":"review","data":{"args":{},"expect":{"op":"eq","path":"contracts.broker_one_round_guard","value":true},"tool":"neyvia.second-look.contracts"},"key":"broker_one_round_guard","section":"checks"}
C neyvia.second-look.contracts broker_one_round_guard:neyvia.second-look.contracts() .contracts.broker_one_round_guard == true
-- @record {"chapter":"review","data":{"args":{},"expect":{"op":"eq","path":"contracts.stop_one_round_atomic","value":true},"tool":"neyvia.second-look.contracts"},"key":"stop_one_round_atomic","section":"checks"}
C neyvia.second-look.contracts stop_one_round_atomic:neyvia.second-look.contracts() .contracts.stop_one_round_atomic == true
-- @record {"chapter":"review","data":{"args":{},"expect":{"op":"eq","path":"contracts.coach_before_second_look","value":true},"tool":"neyvia.second-look.contracts"},"key":"coach_before_second_look","section":"checks"}
C neyvia.second-look.contracts coach_before_second_look:neyvia.second-look.contracts() .contracts.coach_before_second_look == true
-- @record {"chapter":"review","data":{"goal":"Require every Second look invariant","inputs":{"$cl_type":"t2"},"steps":[{"action":"inspect","args":{},"check":"broker_one_round_guard","save":"verified"}]},"key":"self-check","section":"procedures"}
P self-check():verified=neyvia.second-look.contracts() C broker_one_round_guard -- Require every Second look invariant
V P self-check -> script why:"typed manual runner; stops at every judgement"
-- @record {"chapter":"review","data":{"failure":"A model predicts an objection without a concrete conversation quote","recovery":"Discard it; no evidence means no objection."},"key":"0","section":"pitfalls"}
X A model predicts an objection without a concrete conversation quote -> Discard it; no evidence means no objection.
-- @record {"chapter":"review","data":{"failure":"A successful command is used to claim unrelated work is live","recovery":"Require a relevant tool ID, actual successful output and its digest; otherwise flag the claim."},"key":"1","section":"pitfalls"}
X A successful command is used to claim unrelated work is live -> Require a relevant tool ID, actual successful output and its digest; otherwise flag the claim.
-- @record {"chapter":"review","data":{"failure":"A model prediction is stored as a confirmed lesson","recovery":"Only an actual human correction or explicit feedback memory can contribute evidence."},"key":"2","section":"pitfalls"}
X A model prediction is stored as a confirmed lesson -> Only an actual human correction or explicit feedback memory can contribute evidence.
-- @record {"chapter":"review","data":"The checker is fallible; the one repair round is not a guarantee of completion.","key":"0","section":"frontier"}
F The checker is fallible; the one repair round is not a guarantee of completion.
-- @record {"chapter":"review","data":"No correction is only an acceptance proxy. Intervened outcomes cannot identify false alarms.","key":"1","section":"frontier"}
F No correction is only an acceptance proxy. Intervened outcomes cannot identify false alarms.
-- @record {"chapter":"review","data":"Historical text-only revisions cannot establish that missing work was executed.","key":"2","section":"frontier"}
F Historical text-only revisions cannot establish that missing work was executed.
-- @record {"chapter":"review","data":"Gate only final claims, questions, plans/recommendations and multi-part answers; trivial replies pass without a model call.","key":"0","section":"guidance"}
M second-look "Gate only final claims, questions, plans/recommendations and multi-part answers; trivial replies pass without a model call." src:"authored manual" state:verified
-- @record {"chapter":"review","data":"Run the unfinished-work coach before Second look. Continue the same session at most once for Second look.","key":"1","section":"guidance"}
M second-look "Run the unfinished-work coach before Second look. Continue the same session at most once for Second look." src:"authored manual" state:verified
-- @record {"chapter":"review","data":"Use actual turn tool calls and outputs for receipts. An edit proves an edit; it cannot prove working or live behavior.","key":"2","section":"guidance"}
M second-look "Use actual turn tool calls and outputs for receipts. An edit proves an edit; it cannot prove working or live behavior." src:"authored manual" state:verified
-- @record {"chapter":"review","data":"Predict the likely next human message from confirmed local corrections; require exact conversation evidence and a known pattern.","key":"3","section":"guidance"}
M second-look "Predict the likely next human message from confirmed local corrections; require exact conversation evidence and a known pattern." src:"authored manual" state:verified
-- @record {"chapter":"review","data":"Never optimize for flattery, extra length or agreement. Preserve named tools, models, scope and authority.","key":"4","section":"guidance"}
M second-look "Never optimize for flattery, extra length or agreement. Preserve named tools, models, scope and authority." src:"authored manual" state:verified
-- @record {"chapter":"review","data":"Grade predictions against the next real human message. Log hits, misses, false alarms and uncertain/intervened outcomes separately.","key":"5","section":"guidance"}
M second-look "Grade predictions against the next real human message. Log hits, misses, false alarms and uncertain/intervened outcomes separately." src:"authored manual" state:verified
-- @record {"chapter":"review","data":"Adjust the confidence threshold only after at least twenty eligible grades and five observable alarms.","key":"6","section":"guidance"}
M second-look "Adjust the confidence threshold only after at least twenty eligible grades and five observable alarms." src:"authored manual" state:verified
-- @record {"chapter":"review","data":"Private quotes, transcript IDs, timestamps, drafts and ledger stay in ignored .neyvia/second-look. The manual carries generic rules and counts only.","key":"7","section":"guidance"}
M second-look "Private quotes, transcript IDs, timestamps, drafts and ledger stay in ignored .neyvia/second-look. The manual carries generic rules and counts only." src:"authored manual" state:verified
-- @record {"chapter":"review","data":"Ask one concrete question in plain words only when its answer changes the next action. Confirmed examples: 3.","key":"8","section":"guidance"}
M second-look "Ask one concrete question in plain words only when its answer changes the next action. Confirmed examples: 3." src:"authored manual" state:verified
-- @record {"chapter":"review","data":"Read and use the relevant existing plan and earlier decisions rather than recreating or forgetting them. Confirmed examples: 3.","key":"9","section":"guidance"}
M second-look "Read and use the relevant existing plan and earlier decisions rather than recreating or forgetting them. Confirmed examples: 3." src:"authored manual" state:verified
-- @record {"chapter":"review","data":"Report observed limitations and failures directly; do not invent outcomes, evidence or agreement. Confirmed examples: 5.","key":"10","section":"guidance"}
M second-look "Report observed limitations and failures directly; do not invent outcomes, evidence or agreement. Confirmed examples: 5." src:"authored manual" state:verified
-- @record {"chapter":"review","data":"Account for every item in a multi-part request before ending the turn. Confirmed examples: 3.","key":"11","section":"guidance"}
M second-look "Account for every item in a multi-part request before ending the turn. Confirmed examples: 3." src:"authored manual" state:verified
-- @record {"chapter":"review","data":"Continue already-authorized work; do not stop to ask again without a new authority boundary. Confirmed examples: 6.","key":"12","section":"guidance"}
M second-look "Continue already-authorized work; do not stop to ask again without a new authority boundary. Confirmed examples: 6." src:"authored manual" state:verified
-- @record {"chapter":"review","data":"Preserve existing work and explicit file, process and publication boundaries. Confirmed examples: 3.","key":"13","section":"guidance"}
M second-look "Preserve existing work and explicit file, process and publication boundaries. Confirmed examples: 3." src:"authored manual" state:verified
-- @record {"chapter":"review","data":"Bind completion, working and live claims to relevant tool output from this turn; state the verified boundary. Confirmed examples: 3.","key":"14","section":"guidance"}
M second-look "Bind completion, working and live claims to relevant tool output from this turn; state the verified boundary. Confirmed examples: 3." src:"authored manual" state:verified
-- @record {"chapter":"review","data":"Finish every requested part; do not replace the task with a smaller proposal or prototype. Confirmed examples: 5.","key":"15","section":"guidance"}
M second-look "Finish every requested part; do not replace the task with a smaller proposal or prototype. Confirmed examples: 5." src:"authored manual" state:verified
-- @record {"chapter":"review","data":"Keep the named model, tool, route and target; disclose a real blocker before substituting. Confirmed examples: 4.","key":"16","section":"guidance"}
M second-look "Keep the named model, tool, route and target; disclose a real blocker before substituting. Confirmed examples: 4." src:"authored manual" state:verified
-- @record {"chapter":"review","data":"Compare the rendered result with the requested visual direction; inspection is required for a visual claim. Confirmed examples: 4.","key":"17","section":"guidance"}
M second-look "Compare the rendered result with the requested visual direction; inspection is required for a visual claim. Confirmed examples: 4." src:"authored manual" state:verified
