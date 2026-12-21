{
  description = "Sona Magnifier: a screen magnifier for people with low vision";

  inputs.nixpkgs.url = "github:NixOS/nixpkgs/nixos-unstable";

  outputs = { self, nixpkgs }:
    let
      system = "x86_64-linux";
      pkgs = nixpkgs.legacyPackages.${system};
    in {
      packages.${system} = rec {
        sona-magnifier = pkgs.callPackage ./package.nix { };
        default = sona-magnifier;
        test-python = pkgs.callPackage ./tests/test-python.nix { };
      };
      apps.${system}.default = {
        type = "app";
        program = "${self.packages.${system}.default}/bin/sona-magnifier";
      };
      overlays.default = final: prev: {
        sona-magnifier = final.callPackage ./package.nix { };
      };
    };
}
