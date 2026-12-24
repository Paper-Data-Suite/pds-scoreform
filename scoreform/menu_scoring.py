"""Interactive scan/menu scoring workflows for ScoreForm."""

import os

from pds_core.scan_routes import scans_inbox_dir

from scoreform import workspace
from scoreform.assignment_context import AssignmentContextSession
from scoreform.cli_score import run_score
from scoreform.guided_scan_workflow import launch_guided_scan_to_results
from scoreform.menu_navigation import (
    parse_scoreform_navigation,
    print_invalid_navigation,
    print_scoreform_navigation_options,
)
from scoreform.scan_duplicate_preflight import (
    check_duplicate_scan_content,
    format_duplicate_scan_warning,
)
from scoreform.workflows import (
    clear_screen,
    discover_pds2_scans_in_inbox,
    normalize_path_input,
    parse_single_selection,
    pause_for_user,
    print_menu_header,
)


def prompt_select_scan_from_inbox(scans_dir=None):
    """Prompt for one supported scan file from scans_dir."""
    if scans_dir is None:
        workspace_root = workspace.get_scoreform_workspace_root()
        scans_dir = os.fspath(scans_inbox_dir(workspace_root))

    clear_screen()
    print_menu_header("Select a Scan")
    scans = discover_pds2_scans_in_inbox(scans_dir)
    if not scans:
        print(f"No scans found in {scans_dir}.")
        print(f"Place scanned PDFs or images in {scans_dir}, then try again.")
        print()
        pause_for_user()
        return None

    print(f"Available scans in {scans_dir}:")
    print()
    for index, scan_path in enumerate(scans, start=1):
        print(f"{index}. {os.path.basename(scan_path)}")
    print_scoreform_navigation_options()
    print()

    try:
        selection = input("Select scan: ")
        if parse_scoreform_navigation(selection) is not None:
            return None
        return parse_single_selection(selection, scans, "scan")
    except ValueError as e:
        print()
        print(f"Error: {e}")
        print()
        pause_for_user()
        return None


def prompt_scoring_input_file():
    """Prompt for the input scan path used by interactive menu scoring."""
    while True:
        clear_screen()
        print_menu_header("Score Scanned Responses")
        print("1. Choose a file from scans_inbox")
        print("2. Enter a custom path")
        print_scoreform_navigation_options()
        print()

        choice = input("Select an option: ").strip()
        print()

        navigation = parse_scoreform_navigation(choice)
        if navigation is not None or choice == "3":
            return None

        if choice == "1":
            selected_scan = prompt_select_scan_from_inbox()
            if selected_scan:
                return selected_scan

        elif choice == "2":
            clear_screen()
            print_menu_header("Score Scanned Responses")
            input_file = normalize_path_input(input("Input scan/PDF/image path: "))
            if not input_file:
                print("Input file path is required.")
                print()
                pause_for_user()
                continue
            return input_file

        else:
            print(f"Invalid selection: {choice}.")
            print_invalid_navigation()
            print()
            pause_for_user()


def run_menu_qr_aware_routed_scoring(
    input_file,
    *,
    context_session: AssignmentContextSession | None = None,
):
    """Run the menu's continuous retained PDS2 scan-to-results workflow."""
    root = workspace.get_scoreform_workspace_root()
    try:
        preflight = check_duplicate_scan_content(input_file, workspace_root=root)
    except (OSError, ValueError):
        preflight = None
    if preflight is not None and preflight.is_duplicate:
        clear_screen()
        print_menu_header("Duplicate Scan Detected")
        print(format_duplicate_scan_warning(preflight))
        print()
        confirm = input(
            "Continue processing this identical scan anyway? [y/N]: "
        ).strip().casefold()
        if confirm not in {"y", "yes"}:
            print()
            print(
                "Scan processing cancelled. Existing retained evidence and "
                "results are unchanged."
            )
            print()
            pause_for_user()
            return 0

    session = (
        AssignmentContextSession() if context_session is None else context_session
    )
    return launch_guided_scan_to_results(
        input_file,
        context_session=session,
    )


def run_menu_manual_scoring(input_file):
    """Run manual menu scoring with a required answer key."""
    clear_screen()
    print_menu_header("Manual Scoring with Answer Key")
    print("Selected scan:")
    print(input_file)
    print()

    answer_key = normalize_path_input(input("Answer key JSON path: "))
    if not answer_key:
        print()
        print("Answer key JSON path is required for manual scoring.")
        print()
        pause_for_user()
        return False

    output_csv = normalize_path_input(
        input("Output CSV path (blank for default local results): ")
    )

    if output_csv:
        args = [input_file, output_csv, answer_key]
    else:
        args = [input_file, answer_key]

    run_score(args)
    print()
    pause_for_user()
    return True


def prompt_scoring_mode(
    input_file,
    *,
    context_session: AssignmentContextSession | None = None,
):
    """Prompt for guided retained PDS2 processing or distinct manual scoring."""
    while True:
        clear_screen()
        print_menu_header("Select Scoring Mode")
        print("Selected scan:")
        print(input_file)
        print()
        print("Scoring mode:")
        print()
        print("1. Retained PDS2 Core page dispatch (recommended)")
        print("2. Manual scoring with answer key")
        print_scoreform_navigation_options()
        print()

        choice = input("Select an option: ").strip()
        print()

        navigation = parse_scoreform_navigation(choice)
        if navigation is not None or choice == "3":
            return

        if choice == "1":
            run_menu_qr_aware_routed_scoring(
                input_file,
                context_session=context_session,
            )
            return

        if choice == "2":
            if run_menu_manual_scoring(input_file):
                return
            continue

        print(f"Invalid selection: {choice}.")
        print_invalid_navigation()
        print()
        pause_for_user()
