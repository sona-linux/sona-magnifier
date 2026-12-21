# A Python with GTK and the X library, for the private-display test's own
# helper windows and checks (tests/run-private-display-test.sh).
{ stdenv, python3, gobject-introspection, wrapGAppsHook3, makeWrapper, gtk3, at-spi2-core }:

let
  py = python3.withPackages (ps: with ps; [ pygobject3 pycairo python-xlib numpy ]);
in
stdenv.mkDerivation {
  name = "sona-magnifier-test-python";
  dontUnpack = true;
  nativeBuildInputs = [ gobject-introspection wrapGAppsHook3 makeWrapper ];
  buildInputs = [ gtk3 at-spi2-core ];
  dontWrapGApps = true;
  installPhase = "mkdir -p $out/bin";
  postFixup = ''
    makeWrapper ${py}/bin/python3 $out/bin/test-python "''${gappsWrapperArgs[@]}"
  '';
}
