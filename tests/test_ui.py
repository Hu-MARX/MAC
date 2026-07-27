from pathlib import Path


UI_DIR = Path(__file__).resolve().parent.parent / "mac" / "ui"


def test_legacy_control_binding_cannot_override_structured_actions():
    script = (UI_DIR / "app.js").read_text(encoding="utf-8")
    actions = (
        UI_DIR / "goals" / "actions.js").read_text(encoding="utf-8")

    assert 'querySelectorAll(".controls button")' not in script
    assert (
        'querySelectorAll(".goal-head .controls button[data-act]")'
        in script
    )
    assert 'select("#btn-v2-accept").onclick' in actions


def test_accept_button_stays_available_after_acceptance():
    app = (UI_DIR / "app.js").read_text(encoding="utf-8")
    actions = (
        UI_DIR / "goals" / "actions.js").read_text(encoding="utf-8")

    assert '["awaiting_acceptance", "accepted"].includes(g.status)' in app
    assert 'button.dataset.goalStatus === "accepted"' in actions


def test_manual_verification_uses_the_rendered_goal_id():
    script = (UI_DIR / "app.js").read_text(encoding="utf-8")

    assert (
        "`/api/v2/goals/${g.id}/verifications/${verification.id}`"
        in script
    )
    assert (
        "`/api/v2/goals/${currentGoalId}/verifications/"
        "${verification.id}`"
        not in script
    )


def test_user_action_modal_closes_only_after_success():
    script = (UI_DIR / "app.js").read_text(encoding="utf-8")
    submit_handler = script.split('$("#ua-submit").onclick', 1)[1].split(
        '$("#ua-skip").onclick', 1)[0]

    assert submit_handler.index("await api.send") < submit_handler.index(
        "hideUserActionModal()"
    )
    assert "输入内容已保留" in submit_handler


def test_frontend_checks_protocol_before_mutations():
    script = (UI_DIR / "api.js").read_text(encoding="utf-8")

    assert "const UI_PROTOCOL_VERSION = 2" in script
    assert '`/api/meta?ui=${UI_PROTOCOL_VERSION}&attempt=${attempt}`' in script
    assert "await compatibilityPromise" in script
    assert "PROTOCOL_MISMATCH" in script
    assert 'cache: method === "GET" ? "no-store" : "default"' in script
    assert "attempt < 3" in script

    imports = []
    for path in UI_DIR.rglob("*.js"):
        imports.extend(
            line.strip() for line in path.read_text(encoding="utf-8").splitlines()
            if "api.js?v=" in line)
    assert imports
    assert all("api.js?v=phase25" in line for line in imports)


def test_requests_are_bounded_and_websocket_reconnects_with_backoff():
    api_script = (UI_DIR / "api.js").read_text(encoding="utf-8")
    realtime_script = (UI_DIR / "realtime.js").read_text(encoding="utf-8")

    assert "new AbortController()" in api_script
    assert "REQUEST_TIMEOUT" in api_script
    assert (
        'location.protocol === "https:" ? "wss" : "ws"'
        in realtime_script
    )
    assert "Math.min(30000" in realtime_script


def test_goal_detail_drops_out_of_order_responses():
    script = (UI_DIR / "app.js").read_text(encoding="utf-8")

    assert "const requestSequence = ++detailRequestSequence" in script
    assert "requestSequence !== detailRequestSequence" in script


def test_api_errors_use_non_blocking_page_notice():
    script = (UI_DIR / "api.js").read_text(encoding="utf-8")
    notifications = (
        UI_DIR / "notifications.js").read_text(encoding="utf-8")
    html = (UI_DIR / "index.html").read_text(encoding="utf-8")

    assert 'id="app-notice"' in html
    assert "function notify" in notifications
    send_handler = script.split("async send(", 1)[1].split(
        "\n  },\n};", 1)[0]
    assert "notify(" in send_handler
    assert "alert(" not in send_handler


def test_frontend_foundations_are_real_es_modules():
    html = (UI_DIR / "index.html").read_text(encoding="utf-8")
    app = (UI_DIR / "app.js").read_text(encoding="utf-8")

    assert '<script type="module"' in html
    assert 'from "./api.js?v=phase25"' in app
    assert 'from "./realtime.js?v=phase19"' in app
    assert 'from "./workflow.js?v=phase19"' in app


def test_workflow_maps_internal_states_to_chinese_stages():
    workflow = (UI_DIR / "workflow.js").read_text(encoding="utf-8")
    app = (UI_DIR / "app.js").read_text(encoding="utf-8")
    html = (UI_DIR / "index.html").read_text(encoding="utf-8")

    assert 'awaiting_acceptance: ["等待最终确认", 4]' in workflow
    assert 'accepted: ["已完成", 5]' in workflow
    assert "renderWorkflow($(\"#goal-workflow\"), g.status)" in app
    assert "statusLabel(g.status)" in app
    assert 'id="goal-workflow"' in html


def test_goal_modules_hide_list_runs_and_action_implementations():
    app = (UI_DIR / "app.js").read_text(encoding="utf-8")
    actions = (
        UI_DIR / "goals" / "actions.js").read_text(encoding="utf-8")
    runs = (UI_DIR / "goals" / "runs.js").read_text(encoding="utf-8")
    goal_list = (UI_DIR / "goals" / "list.js").read_text(encoding="utf-8")

    assert "renderGoalList(goals" in app
    assert "runViews.renderRuns(d.runs)" in app
    assert "bindStructuredActions({" in app
    assert "export function bindStructuredActions" in actions
    assert "export const runViews" in runs
    assert "export function renderGoalList" in goal_list
    assert "$(\"#btn-v2-accept\").onclick" not in app


def test_goal_list_supports_search_status_filter_and_pagination():
    goal_list = (UI_DIR / "goals" / "list.js").read_text(encoding="utf-8")
    html = (UI_DIR / "index.html").read_text(encoding="utf-8")

    assert "const PAGE_SIZE = 10" in goal_list
    assert "filteredGoals()" in goal_list
    assert 'id="goal-search"' in html
    assert 'id="goal-status-filter"' in html
    assert 'id="goal-page-next"' in html


def test_agent_settings_coordination_is_isolated_from_app():
    app = (UI_DIR / "app.js").read_text(encoding="utf-8")
    settings = (
        UI_DIR / "agents" / "settings.js").read_text(encoding="utf-8")

    assert 'from "./agents/settings.js?v=phase24"' in app
    assert "agentSettings.bind({ cardRenderer: renderAgentCard })" in app
    assert "async function renderRoles" not in app
    assert "async function renderPool" in settings
    assert "export const agentSettings" in settings


def test_agent_settings_support_filtering_and_serial_batch_test():
    app = (UI_DIR / "app.js").read_text(encoding="utf-8")
    settings = (
        UI_DIR / "agents" / "settings.js").read_text(encoding="utf-8")
    html = (UI_DIR / "index.html").read_text(encoding="utf-8")

    assert 'id="agent-search"' in html
    assert 'id="agent-availability-filter"' in html
    assert 'id="btn-scan-agents"' in html
    assert 'id="btn-test-visible-agents"' in html
    assert "function visibleAgents()" in settings
    assert 'api.send("POST", "/api/agents/scan")' in settings
    assert "for (let index = 0; index < targets.length; index += 1)" in settings
    assert "Promise.all(targets" not in settings
    assert "card.dataset.agentId = a.id" in app


def test_model_profile_management_ui_is_available():
    settings = (
        UI_DIR / "agents" / "settings.js").read_text(encoding="utf-8")
    models = (
        UI_DIR / "agents" / "models.js").read_text(encoding="utf-8")
    html = (UI_DIR / "index.html").read_text(encoding="utf-8")

    for element_id in (
            "model-profile-cards", "model-profile-form", "mp-agent",
            "mp-provider", "mp-model", "mp-description", "mp-quality",
            "mp-cost", "mp-enabled", "btn-save-model-profile"):
        assert f'id="{element_id}"' in html
    assert 'from "./models.js?v=phase24"' in settings
    assert 'api.send("POST", "/api/model-profiles"' in models
    assert 'api.send("PUT", `/api/model-profiles/${editingId}`' in models
    assert 'api.send("DELETE", `/api/model-profiles/${profile.id}`' in models
    assert "/test`" in models


def test_current_stage_guidance_is_rendered():
    workflow = (UI_DIR / "workflow.js").read_text(encoding="utf-8")
    app = (UI_DIR / "app.js").read_text(encoding="utf-8")
    html = (UI_DIR / "index.html").read_text(encoding="utf-8")

    assert "const STAGE_GUIDANCE" in workflow
    assert "export function renderStageFocus" in workflow
    assert 'id="goal-stage-focus"' in html
    assert 'renderStageFocus($("#goal-stage-focus"), g.status)' in app


def test_structured_plan_shows_full_details_before_approval():
    app = (UI_DIR / "app.js").read_text(encoding="utf-8")
    html = (UI_DIR / "index.html").read_text(encoding="utf-8")
    css = (UI_DIR / "style.css").read_text(encoding="utf-8")

    assert 'id="v2-plan-view"' in html
    assert 'class="plan-step-description"' in app
    assert '"plan-step-paths", step.allowed_paths' in app
    assert '"plan-step-commands", step.verification_commands' in app
    assert '"plan-step-criteria", step.acceptance_criteria' in app
    assert "step.description" in app
    assert "step.allowed_paths" in app
    assert "step.verification_commands" in app
    assert "step.acceptance_criteria" in app
    assert "#v2-plan-view" in css
    assert ".plan-step-detail" in css


def test_system_page_exposes_safe_restart_and_runtime_logs():
    app = (UI_DIR / "app.js").read_text(encoding="utf-8")
    system = (UI_DIR / "system.js").read_text(encoding="utf-8")
    html = (UI_DIR / "index.html").read_text(encoding="utf-8")

    assert 'id="btn-system-restart"' in html
    assert 'id="system-runtime-log"' in html
    assert '"/api/system/runtime?tail=200"' in system
    assert '"/api/system/restart", { force: false }' in system
    assert "observedOffline" in system
    assert "systemPage.bind()" in app


def test_system_page_exposes_release_update_controls():
    system = (UI_DIR / "system.js").read_text(encoding="utf-8")
    html = (UI_DIR / "index.html").read_text(encoding="utf-8")

    assert 'id="system-update"' in html
    assert 'id="btn-system-update-check"' in html
    assert 'id="btn-system-update-apply"' in html
    assert 'api.get("/api/system/update")' in system
    assert '"/api/system/update", {}' in system
    assert "waitForRestart" in system


def test_release_workflow_builds_all_supported_platforms():
    workflow = (
        UI_DIR.parent.parent / ".github" / "workflows" / "release.yml"
    ).read_text(encoding="utf-8")

    assert 'tags:\n      - "v*"' in workflow
    assert "permissions:\n  contents: write" in workflow
    for asset in (
            "MAC-windows.zip", "MAC-linux.tar.gz", "MAC-macos.tar.gz"):
        assert asset in workflow
    assert "python -m pytest -q" in workflow
    assert "gh release create" in workflow


def test_system_audit_is_cursor_paginated_in_its_own_module():
    app = (UI_DIR / "app.js").read_text(encoding="utf-8")
    system = (UI_DIR / "system.js").read_text(encoding="utf-8")
    html = (UI_DIR / "index.html").read_text(encoding="utf-8")

    assert 'from "./system.js?v=phase27"' in app
    assert "function loadSystemStatus" not in app
    assert 'api.get(`/api/system/audit${query}`)' in system
    assert "next_cursor" in system
    assert 'id="btn-system-audit-more"' in html
