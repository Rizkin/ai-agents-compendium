from compendium.lanes import lane_command


def test_lane_command_keeps_argv_and_adds_headless_system_prompt():
    assert lane_command("C-01") == [
        "claude",
        "-p",
        "--model",
        "haiku",
        "--permission-mode",
        "auto",
        "--append-system-prompt",
        (
            "You are a headless lane. Never use run_in_background. "
            "Run bin/build and every long command in the foreground. "
            "Do not end your turn until the Task is merged or blocked."
        ),
        "/forge next ai-agents-compendium C-01",
    ]
