"""services/tests/test_subscription_bootstrap.py — entity-manager keeps its subscriptions from the serving worker."""

import os

_EM_API_PATH = os.path.join(
    os.path.dirname(__file__),
    "..", "entity-manager", "entity_management_api.py"
)


def test_entity_manager_starts_the_subscription_heal_thread():
    """entity_management_api starts the heal thread at import, after the blueprints, before main."""
    with open(_EM_API_PATH) as f:
        src = f.read()

    start = src.find("_registration_subscriptions.start_heal_thread()")
    assert start > 0, "entity_management_api must start the subscription heal thread"
    assert "_bootstrap_subscriptions_at_startup" not in src, "the one-shot startup bootstrap is replaced"

    blueprint_line = src.rfind("app.register_blueprint", 0, start)
    assert blueprint_line > 0, "The heal thread must start AFTER the blueprints (app fully initialized)"

    main_guard = src.find("if __name__ == '__main__':")
    if main_guard > 0:
        assert start < main_guard, "The heal thread must start BEFORE the if __name__ guard"
