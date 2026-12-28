{ lib, python3, gobject-introspection, wrapGAppsHook3, gtk3, at-spi2-core, speechd-minimal }:

python3.pkgs.buildPythonApplication {
  pname = "sona-magnifier";
  version = "2026.12.27";
  pyproject = true;

  src = lib.fileset.toSource {
    root = ./.;
    fileset = lib.fileset.unions [ ./pyproject.toml ./sona_magnifier ./data ./tests ];
  };

  build-system = [ python3.pkgs.setuptools ];
  nativeBuildInputs = [ gobject-introspection wrapGAppsHook3 ];
  buildInputs = [ gtk3 at-spi2-core ];
  dependencies = (with python3.pkgs; [ pygobject3 pycairo python-xlib numpy ])
    # Speech Dispatcher's Python module, as Orca uses it.
    ++ [ speechd-minimal ];

  dontWrapGApps = true;
  preFixup = ''
    makeWrapperArgs+=("''${gappsWrapperArgs[@]}")
  '';

  postInstall = ''
    install -Dm644 data/sona-magnifier.desktop $out/share/applications/sona-magnifier.desktop
  '';

  # What needs no X server is checked at build time; for the rest there is
  # tests/run-private-display-test.sh.
  nativeCheckInputs = [ python3.pkgs.pytestCheckHook ];
  enabledTestPaths = [
    "tests/test_drawing.py"
    "tests/test_filters.py"
    "tests/test_focus_box.py"
    "tests/test_hotkeys.py"
    "tests/test_settings.py"
    "tests/test_tracking.py"
  ];

  meta = {
    description = "Screen magnifier for low vision: full screen or lens, color filters, reads highlighted text aloud";
    license = lib.licenses.gpl3Plus;
    mainProgram = "sona-magnifier";
    platforms = lib.platforms.linux;
  };
}
