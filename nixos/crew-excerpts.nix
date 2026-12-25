# Excerpts, copied unchanged, from the NixOS module that installs crew. Not a module that builds by itself:
# `cfg`, `vault`, `ntfy` and `machineName` are defined in the parts left out.

# --- home.nix: phone alerts
  # ntfy is LAN-only, so a push must never fail whatever sends it.
  brain-alert = pkgs.writeShellApplication {
    name = "brain-alert";
    runtimeInputs = [ pkgs.curl ];
    text = ''
      curl -sS -m 10 -H "Title: ''${1:-brain}" -H "Priority: ''${3:-high}" -H "Tags: warning" \
        -d "''${2:-}" ${ntfy} >/dev/null || true
    '';
  };

# --- home.nix: alert when the service fails
  # The OnFailure= target: the instance is the failed unit, and the journal tail says why.
  # OnFailure= also fires on each usage-limit exit that is about to be retried; only the final
  # failure alerts.
  brain-alert-unit = pkgs.writeShellScript "brain-alert-unit" ''
    [ "$(${pkgs.systemd}/bin/systemctl --user show -P SubState "$1")" = auto-restart ] && exit 0
    ${brain-alert}/bin/brain-alert "$1 failed on ${machineName}" \
      "$(${pkgs.systemd}/bin/journalctl --user -u "$1" -n 5 -o cat)"
  '';

# --- home.nix: the crew command
  # The milestone runner behind /crew. It is read from the vault, so an edit needs only
  # `systemctl --user restart crew`. The checks it runs need the user's own tools, as in brain-agent.
  crew = pkgs.writeShellApplication {
    name = "crew";
    text = ''
      export PATH="$HOME/.local/bin:$PATH:${config.home.profileDirectory}/bin:/run/current-system/sw/bin"
      exec ${pkgs.python3}/bin/python3 -u ${lib.escapeShellArg vault}/.skills/crew/crew.py "$@"
    '';
  };

# --- home.nix: failure hook
  alertOnFailure = {
    OnFailure = [ "brain-alert@%n.service" ];
  };

# --- home.nix: the /crew skill
    home.file.".claude/skills/crew" = lib.mkIf cfg.crew {
      source = config.lib.file.mkOutOfStoreSymlink "${vault}/.skills/crew";
    };

# --- home.nix: the alert unit
      "brain-alert@" = {
        Unit.Description = "Second brain: alert that %i failed";
        Service = {
          Type = "oneshot";
          ExecStart = "${brain-alert-unit} %i";
        };
      };

# --- home.nix: the crew service
    // lib.optionalAttrs cfg.crew {
      crew = {
        Unit = alertOnFailure // {
          Description = "Crew: runs a plan's milestones as Claude chats, and serves the feed Dash reads";
          StartLimitBurst = 5;
          StartLimitIntervalSec = "10min";
        };
        Service = {
          ExecStart = "${crew}/bin/crew serve";
          Restart = "on-failure";
          RestartSec = 10;
          # The chats run in this unit's cgroup: a restart of the runner must not end them.
          KillMode = "process";
        };
        Install.WantedBy = [ "default.target" ];
      };
    }

# --- nixos.nix: the feed port
      # crew.py's read-only feed, for Dash.
      (lib.mkIf cfg.crew { networking.firewall.allowedTCPPorts = [ 8791 ]; })
