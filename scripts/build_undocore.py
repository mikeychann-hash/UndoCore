"""Build UndoCore.pyz alongside the Windows launchers."""
if __package__:
    from .build_portable import main
else:
    from build_portable import main


if __name__ == "__main__":
    main()
