from vector365.shared.roles import Role, allowed


def test_observer_can_only_send_sightings():
    assert allowed(Role.OBSERVER, "sightings")
    assert not allowed(Role.OBSERVER, "tag.create")
    assert not allowed(Role.OBSERVER, "wallop.create")


def test_controller_can_wallop_but_not_handle_wallops():
    assert allowed(Role.CONTROLLER, "wallop.create")
    assert not allowed(Role.CONTROLLER, "wallop.resolve")
    assert not allowed(Role.CONTROLLER, "pilot_identity.view")


def test_supervisor_extras():
    for action in ("wallop.ack", "wallop.resolve", "profile.set", "force_disconnect", "pilot_identity.view"):
        assert allowed(Role.SUPERVISOR, action)


def test_unknown_action_denied():
    assert not allowed(Role.SUPERVISOR, "launch.missiles")
