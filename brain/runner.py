"""`brain runner`: walk someone through giving a brain its own GitLab runner.

GitLab hands out runner tokens only in its web pages, and the runner runs on another
machine, so this cannot be done for the person. `brain runner`:

1. writes the GitLab Pages CI file if the brain has none;
2. writes a setup script for the machine that will build the site. The script checks
   GitLab Runner (and Docker, or brain and Node for a shell runner), makes the runner
   trust the server's certificate (company certificate authorities included), asks for
   the token, registers the runner and checks it;
3. prints the steps, with this brain's GitLab links.
The token is typed on that machine, into the script; `brain` never sees it.
"""

from __future__ import annotations

import re
from pathlib import Path

from brain import build, settings
from brain.project import Brain, BrainError, git

EXECUTORS = ("docker", "shell")


def project_url(brain: Brain) -> str:
    url = git(brain.root, "remote", "get-url", "origin").stdout.strip()
    if not url:
        raise BrainError("this brain has no GitLab project yet: `git remote add origin <url>` "
                         "and `brain sync` first")
    m = re.match(r"^(?:ssh://)?git@([^:/]+)[:/](.+)$", url)
    if m:
        url = f"https://{m.group(1)}/{m.group(2)}"
    url = re.sub(r"^(https?://)[^@/]+@", r"\1", url)  # never repeat credentials
    return url.removesuffix("/").removesuffix(".git")


def setup(brain: Brain, executor: str = "docker", script: Path | None = None) -> list[str]:
    if executor not in EXECUTORS:
        raise BrainError(f"--executor must be one of {', '.join(EXECUTORS)}")
    project = project_url(brain)
    gitlab = "/".join(project.split("/")[:3])
    host = gitlab.split("//", 1)[1]
    tag = settings.load().get("runner_tag")
    out = [f"Runner for {project}"]

    ci = brain.root / ".gitlab-ci.yml"
    if ci.exists():
        out.append("  CI file: .gitlab-ci.yml is there")
    else:
        build._write_ci(brain, tag)
        out.append("  CI file: .gitlab-ci.yml written now: run `brain sync` to push it")

    script = (script or brain.cache / "setup-runner.sh").expanduser().resolve()
    script.parent.mkdir(parents=True, exist_ok=True)
    name = re.sub(r"[^a-z0-9-]+", "-", f"brain-{brain.root.name}".lower()).strip("-")
    script.write_text(SCRIPT.format(gitlab=gitlab, host=host, project=project, executor=executor,
                                    name=name, tag=tag or ""),
                      encoding="utf-8", newline="\n")
    tick = f'give it the tag "{tag}"' if tag else 'tick "Run untagged jobs"'
    out += [
        "",
        "1. Choose the machine that will build the site: it should stay on, run Linux, and have",
        "   Docker" + (" (or use --executor shell)." if executor == "docker"
                      else " not needed: a shell runner uses the brain and Node 22 installed there."),
        "",
        "2. Copy the setup script to that machine and run it there:",
        f"     {script}",
        f"     scp \"{script}\" <you>@<machine>:   then on the machine:   bash setup-runner.sh",
        "   It checks GitLab Runner" + (" and Docker" if executor == "docker" else ", brain and Node")
        + ", sorts out the server's certificate, asks for the token, registers the runner and checks it.",
        "",
        "3. When it asks for the token, open this page in your browser:",
        f"     {project}/-/settings/ci_cd   ->  Runners  ->  New project runner",
        f"   {tick[0].upper() + tick[1:]}, click Create runner, and copy the token (glrt-...).",
        "   Paste it into the script. The token stays on that machine.",
        "",
        "4. Start the first build: `brain sync` here, or in GitLab Build -> Pipelines -> Run pipeline.",
        "   Watch it under Build -> Pipelines; when it passes, Deploy -> Pages shows the site's address.",
        "   \"stuck\" means no runner has picked the job up: check the runner shows as online under",
        "   Settings -> CI/CD -> Runners.",
    ]
    return out


SCRIPT = r"""#!/usr/bin/env bash
# Registers a GitLab runner that builds and publishes the brain {project}.
# Written by `brain runner`. Run it on the machine that will build the site:
#     bash setup-runner.sh
# It asks for the runner token (GitLab: {project}/-/settings/ci_cd -> Runners ->
# New project runner) and never stores it anywhere but GitLab Runner's own config.
set -euo pipefail

GITLAB="{gitlab}"
HOST="{host}"
PROJECT="{project}"
EXECUTOR="${{EXECUTOR:-{executor}}}"
NAME="{name}-$(hostname -s)"
TAG="{tag}"
CA_FILE="/etc/gitlab-runner/certs/$HOST.crt"

step() {{ printf '\n== %s\n' "$*"; }}
stop() {{ printf '\nSTOPPED: %s\n' "$*" >&2; exit 1; }}

step "1. GitLab Runner"
if ! command -v gitlab-runner > /dev/null; then
  echo "GitLab Runner is not installed. Install it (https://docs.gitlab.com/runner/install/):"
  echo "  Ubuntu/Debian: curl -L https://packages.gitlab.com/install/repositories/runner/gitlab-runner/script.deb.sh | sudo bash && sudo apt-get install gitlab-runner"
  echo "  RHEL/Rocky:    curl -L https://packages.gitlab.com/install/repositories/runner/gitlab-runner/script.rpm.sh | sudo bash && sudo dnf install gitlab-runner"
  stop "install GitLab Runner, then run this script again"
fi
gitlab-runner --version | head -1

if [ "$EXECUTOR" = docker ]; then
  step "2. Docker"
  command -v docker > /dev/null || stop "Docker is not installed: install it, or run: EXECUTOR=shell bash setup-runner.sh"
  docker --version
  if id gitlab-runner > /dev/null 2>&1 && ! id -nG gitlab-runner | grep -qw docker; then
    echo "Letting the gitlab-runner user use Docker"
    sudo usermod -aG docker gitlab-runner
  fi
else
  step "2. brain and Node 22 for the gitlab-runner user"
  sudo -u gitlab-runner -i bash -lc 'command -v brain && node --version' \
    || stop "the gitlab-runner user cannot run brain and node: install build-a-brain and Node 22 for it"
fi

step "3. The server's certificate"
TLS_ARGS=()
if curl -sS -o /dev/null --max-time 20 "$GITLAB"; then
  echo "This machine trusts $HOST's certificate."
else
  echo "This machine does not trust $HOST's certificate (common with company certificate authorities)."
  echo "Saving the certificates the server sends to $CA_FILE"
  sudo mkdir -p "$(dirname "$CA_FILE")"
  openssl s_client -showcerts -connect "$HOST:443" -servername "$HOST" < /dev/null 2> /dev/null \
    | sed -n '/-----BEGIN CERTIFICATE-----/,/-----END CERTIFICATE-----/p' | sudo tee "$CA_FILE" > /dev/null
  if ! curl -sS -o /dev/null --max-time 20 --cacert "$CA_FILE" "$GITLAB"; then
    for bundle in /etc/ssl/certs/ca-certificates.crt /etc/pki/tls/certs/ca-bundle.crt; do
      if [ -f "$bundle" ] && curl -sS -o /dev/null --max-time 20 --cacert "$bundle" "$GITLAB"; then
        echo "Using the system's certificate bundle $bundle"; sudo cp "$bundle" "$CA_FILE"; break
      fi
    done
  fi
  curl -sS -o /dev/null --max-time 20 --cacert "$CA_FILE" "$GITLAB" \
    || stop "still no trusted certificate for $HOST. Ask IT for the company root certificate (PEM), save it as $CA_FILE, and run this script again"
  echo "OK: the runner will use $CA_FILE"
fi
[ -f "$CA_FILE" ] && TLS_ARGS=(--tls-ca-file "$CA_FILE")

step "4. Runner token"
echo "In your browser, open:  $PROJECT/-/settings/ci_cd"
echo "Runners -> New project runner -> $( [ -n "$TAG" ] && echo "tag: $TAG" || echo 'tick "Run untagged jobs"' ) -> Create runner."
echo "Copy the token GitLab shows (it starts with glrt-)."
read -rsp "Paste the token here (not shown): " TOKEN; echo
[ -n "$TOKEN" ] || stop "no token given"

step "5. Registering the runner"
EXTRA=()
[ "$EXECUTOR" = docker ] && EXTRA=(--docker-image node:22)
sudo gitlab-runner register --non-interactive --url "$GITLAB" --token "$TOKEN" \
  --name "$NAME" --executor "$EXECUTOR" "${{EXTRA[@]}}" "${{TLS_ARGS[@]}}"
unset TOKEN

step "6. Checking"
sudo gitlab-runner verify --name "$NAME"
sudo gitlab-runner status || sudo gitlab-runner start

step "Done"
echo "Runner $NAME is registered for $PROJECT."
echo "In GitLab, Settings -> CI/CD -> Runners should show it as online."
echo "Start a build: brain sync from the brain, or Build -> Pipelines -> Run pipeline."
echo "When the pipeline passes, Deploy -> Pages shows the site's address."
"""
