"""Launch Pi Desktop (or its internal, dedicated history runner)."""
import sys

if __name__ == "__main__":
    if sys.argv[1:2] == ["--history-runner"]:
        from pi_desktop.features.history.runner import main

        raise SystemExit(main(sys.argv[2:]))

    from pi_desktop.app import main

    main()
