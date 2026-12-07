// pm2 process definition (alternative to switch-overview.service).
// Run pm2 as the user "switchoverview", never as root. See INSTALL.md.
module.exports = {
  apps: [{
    name: "switch-overview",
    cwd: "/opt/switch-overview",
    script: "/bin/sh",
    // umask: new files are private to the service user, as with systemd
    args: ["-c", "umask 077; exec venv/bin/python -m switch_overview --config /etc/switch-overview/config.yaml --log-level info serve --log-file /var/log/switch-overview/app.log"],
    interpreter: "none",
    autorestart: true,
    restart_delay: 5000,
    max_memory_restart: "1G",
  }],
};
