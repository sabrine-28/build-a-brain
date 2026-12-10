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


def _needs_token(spec: str) -> bool:
    """Whether CI needs a token to pip install `spec` (a private GitHub repository)."""
    if not spec.startswith("git+https://github.com/"):
        return False
    import os
    import subprocess
    url = spec.removeprefix("git+").split("@")[0]
    env = {**os.environ, "GIT_TERMINAL_PROMPT": "0", "GCM_INTERACTIVE": "never", "GIT_ASKPASS": "echo"}
    try:
        proc = subprocess.run(["git", "-c", "credential.helper=", "ls-remote", "--heads", url],
                              capture_output=True, stdin=subprocess.DEVNULL, env=env, timeout=30)
    except (OSError, subprocess.TimeoutExpired):
        return True
    return proc.returncode != 0  # anonymous access refused: private


def pages_address(project: str, domain: str | None) -> str | None:
    """Where GitLab Pages publishes a project: https://<group>.<domain>/<subgroups/project>/."""
    if not domain:
        return None
    path = project.split("://", 1)[-1].split("/", 1)[-1]
    group, _, rest = path.partition("/")
    return f"https://{group.lower()}.{domain.strip('/').removeprefix('https://')}/{rest}/" if rest else None


def setup(brain: Brain, executor: str = "docker", script: Path | None = None,
          site: str | None = None) -> list[str]:
    if executor not in EXECUTORS:
        raise BrainError(f"--executor must be one of {', '.join(EXECUTORS)}")
    project = project_url(brain)
    gitlab = "/".join(project.split("/")[:3])
    host = gitlab.split("//", 1)[1]
    mine = settings.load()
    tag = mine.get("runner_tag")
    out = [f"Runner for {project}"]

    guessed = pages_address(project, mine.get("pages"))
    address = site or guessed
    if address:
        base = re.sub(r"^https?://", "", address).rstrip("/")
        if brain.config.get("base_url") != base:
            brain.config["base_url"] = base
            brain.save_config()
    elif brain.config.get("base_url"):
        address = "https://" + str(brain.config["base_url"]) + "/"
    if address:
        out.append(f"  Site address: {address}" + ("" if site else
                   "  (GitLab Pages: https://<group>.<pages domain>/<project>/)"))
    else:
        out.append("  Site address: GitLab shows it under Deploy -> Pages after the first build "
                   "(`brain config pages <domain>` lets brain work it out)")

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
    pushed = not git(brain.root, "status", "--porcelain", "--", ".gitlab-ci.yml").stdout.strip()
    tool = build._tool_spec()
    private = executor == "docker" and _needs_token(tool)
    n = iter(range(1, 10))
    out += [
        "",
        f"{next(n)}. Choose the machine that will build the site: it should stay on, run Linux, and have",
        "   Docker" + (" (or use --executor shell)." if executor == "docker"
                      else " not needed: a shell runner uses the brain and Node 22 installed there."),
        "",
        f"{next(n)}. Copy the setup script to that machine (keep the colon at the end of the address):",
        f"     scp \"{script}\" <user>@<machine>:",
        "   then, on that machine:",
        "     bash setup-runner.sh",
        "   It checks GitLab Runner" + (" and Docker" if executor == "docker" else ", brain and Node")
        + ", sorts out the server's certificate, asks for the token, registers the runner and checks it.",
        "",
        f"{next(n)}. When it asks for the token, open this page in your browser and expand Runners:",
        f"     {project}/-/settings/ci_cd",
        f"   Newer GitLab: New project runner, {tick}, Create runner, copy the token (glrt-...).",
        "   Older GitLab: under \"Specific runners\", copy the registration token (often GR1348941...).",
        "   Use the copy button next to the token, and paste it into the script. It stays on that machine.",
        "",
        f"{next(n)}. Check the runner: on the same page it should now be listed for this project with a green",
        "   (online) dot. Other runners enabled for this project that take untagged jobs could pick up the",
        "   build instead: to test yours, disable them for this project (\"Disable for this project\").",
    ]
    if private:
        repo = tool.removeprefix("git+").split("@")[0]
        out += [
            "",
            f"{next(n)}. Give the build access to build-a-brain: each build installs it from {repo},",
            "   which is private. Create a read-only token for it (on GitHub: Settings -> Developer",
            "   settings -> Fine-grained tokens, only that repository, Contents: read-only), then add it at",
            f"     {project}/-/settings/ci_cd  ->  Variables  ->  Add variable",
            "   Key GITHUB_TOKEN, the token as value, Mask variable ticked.",
        ]
    out += [
        "",
        f"{next(n)}. Start the first build: " + ("`brain sync` here (it also pushes the CI file)"
                                                 if not pushed else "`brain sync` here")
        + ", or in GitLab Build -> Pipelines -> Run pipeline.",
        "   Watch it under Build -> Pipelines; when it passes, Deploy -> Pages shows the site's address.",
        "   \"stuck\": no runner picked the job up (check step 4). A failed job: open it and read the log.",
        "",
        "   The site's address follows the GitLab project: https://<group>.<pages domain>/<project>/.",
        "   To change the name in it, rename the project's path (Settings -> General -> Advanced ->",
        "   Change path), then `git remote set-url origin <new git URL>` and `brain runner` again.",
        "   A different domain is a custom domain under Deploy -> Pages (needs a DNS entry).",
        "   `brain runner --site <address>` tells the brain its address directly.",
        "",
        "   Already have a working runner on another project (listed under \"Other available runners\")?",
        "   \"Enable for this project\" is a shortcut to all of the above; if it has a tag, put that tag",
        "   under `tags:` in .gitlab-ci.yml (or `brain config runner_tag <tag>` before `brain runner`).",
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
NAME="{name}-$(hostname -s 2> /dev/null || hostname)"
TAG="{tag}"
CA_FILE="/etc/gitlab-runner/certs/$HOST.crt"
RUNNER_CONFIG="/etc/gitlab-runner/config.toml"
SUDO=$([ "$(id -u)" = 0 ] || echo sudo)

step() {{ printf '\n== %s\n' "$*"; }}
stop() {{ printf '\nSTOPPED: %s\n' "$*" >&2; exit 1; }}

WORK=$(mktemp -d)
trap 'rm -rf "$WORK"' EXIT
if [ -n "$SUDO" ]; then
  echo "This script uses sudo for GitLab Runner's files in /etc/gitlab-runner and to register the runner."
  sudo -v || stop "sudo is needed"
fi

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
    $SUDO usermod -aG docker gitlab-runner
  fi
else
  step "2. brain and Node 22 for the gitlab-runner user"
  sudo -u gitlab-runner -i bash -lc 'command -v brain && node --version' \
    || stop "the gitlab-runner user cannot run brain and node: install build-a-brain and Node 22 for it"
fi

step "3. The server's certificate"
# Candidates are put together and tested in $WORK (readable by you); the one that works
# is installed into /etc/gitlab-runner with sudo.
trusts() {{ curl -sS -o /dev/null --max-time 20 --cacert "$1" "$GITLAB" 2> /dev/null; }}

issuer_chain() {{
  # The server's certificate, then its issuers, fetched from the address each certificate
  # names ("CA Issuers"), up to the self-signed root. Writes the issuers to $1.
  local out="$1" cur="$WORK/leaf.pem" i subj iss url
  openssl s_client -showcerts -connect "$HOST:443" -servername "$HOST" < /dev/null 2> /dev/null \
    | sed -n '/-----BEGIN CERTIFICATE-----/,/-----END CERTIFICATE-----/p' > "$WORK/sent.pem"
  [ -s "$WORK/sent.pem" ] || return 1
  awk '/BEGIN CERTIFICATE/{{n++}} n==1' "$WORK/sent.pem" > "$cur"
  awk '/BEGIN CERTIFICATE/{{n++}} n>1' "$WORK/sent.pem" > "$out"   # intermediates it sends
  for i in 1 2 3 4 5; do
    subj=$(openssl x509 -in "$cur" -noout -subject | sed 's/^subject= *//')
    iss=$(openssl x509 -in "$cur" -noout -issuer | sed 's/^issuer= *//')
    [ "$subj" = "$iss" ] && return 0
    url=$(openssl x509 -in "$cur" -noout -text | grep -o 'CA Issuers - URI:[^ ]*' | head -1 | sed 's/CA Issuers - URI://')
    [ -n "$url" ] || return 1
    echo "  fetching the issuer of $subj"
    echo "    from $url"
    curl -sS -f --max-time 20 -o "$WORK/next.crt" "$url" || return 1
    if grep -q "BEGIN CERTIFICATE" "$WORK/next.crt"; then cp "$WORK/next.crt" "$WORK/ca$i.pem"
    else openssl x509 -inform DER -in "$WORK/next.crt" -out "$WORK/ca$i.pem" || return 1; fi
    cat "$WORK/ca$i.pem" >> "$out"
    cur="$WORK/ca$i.pem"
  done
  return 1
}}

CHOSEN=""
if curl -sS -o /dev/null --max-time 20 "$GITLAB" 2> /dev/null; then
  echo "This machine already trusts $HOST's certificate."
else
  echo "This machine does not trust $HOST's certificate (common with company certificate authorities)."
  # 1. The file a previous run (or another runner on this machine) uses.
  for f in "$CA_FILE" $($SUDO grep -ho 'tls-ca-file *= *"[^"]*"' "$RUNNER_CONFIG" 2> /dev/null | sed 's/.*"\(.*\)"/\1/' | sort -u); do
    if $SUDO test -s "$f" && $SUDO cat "$f" > "$WORK/existing.pem" && trusts "$WORK/existing.pem"; then
      echo "Using the certificate file already on this machine: $f"; CHOSEN="$WORK/existing.pem"; break
    fi
  done
  # 2. The server's issuers, up to the root.
  if [ -z "$CHOSEN" ]; then
    echo "Fetching the certificate authorities that issued $HOST's certificate:"
    if issuer_chain "$WORK/chain.pem" && trusts "$WORK/chain.pem"; then CHOSEN="$WORK/chain.pem"; fi
  fi
  # 3. The system's bundle.
  if [ -z "$CHOSEN" ]; then
    for bundle in /etc/ssl/certs/ca-certificates.crt /etc/pki/tls/certs/ca-bundle.crt; do
      if [ -r "$bundle" ] && trusts "$bundle"; then
        echo "Using the system's certificate bundle $bundle"; CHOSEN="$bundle"; break
      fi
    done
  fi
  [ -n "$CHOSEN" ] || stop "no trusted certificate for $HOST. Ask IT for the company root certificate (PEM file), install it with: sudo install -D -m 644 root.pem $CA_FILE ; then run this script again"
  $SUDO mkdir -p "$(dirname "$CA_FILE")"
  $SUDO install -m 644 "$CHOSEN" "$CA_FILE"
  echo "OK: the runner will use $CA_FILE"
fi
TLS_ARGS=()
$SUDO test -s "$CA_FILE" && TLS_ARGS=(--tls-ca-file "$CA_FILE")

step "4. Runner token"
echo "In your browser, open:  $PROJECT/-/settings/ci_cd  and expand Runners."
echo "  Newer GitLab: New project runner -> $( [ -n "$TAG" ] && echo "tag: $TAG" || echo 'tick "Run untagged jobs"' ) -> Create runner;"
echo "                copy the token it shows (glrt-...)."
echo "  Older GitLab: under \"Specific runners\", copy the registration token (often GR1348941...)."
if [ -n "${{RUNNER_TOKEN:-}}" ]; then
  TOKEN="$RUNNER_TOKEN"; echo "Using the token in RUNNER_TOKEN."
else
  read -rsp "Paste the token here (not shown): " TOKEN; echo
fi
# Pasting can bring invisible characters along (a carriage return, a terminal's
# bracketed-paste codes, spaces): keep only the characters a token has.
TOKEN=$(printf '%s' "$TOKEN" | sed 's/\x1b\[20[01]~//g' | tr -cd 'A-Za-z0-9._-')
[ -n "$TOKEN" ] || stop "no token given"
echo "Token: ${{TOKEN:0:5}}... (${{#TOKEN}} characters)"
case "$TOKEN" in
  glrt-*) KIND=runner ;;
  glpat-*|ghp_*|github_pat_*) stop "that is an access token, not a runner token: copy the token from the project's Runners settings" ;;
  *) KIND=registration ;;
esac
CURL_CA=()
$SUDO test -s "$CA_FILE" && $SUDO cat "$CA_FILE" > "$WORK/ca.pem" && CURL_CA=(--cacert "$WORK/ca.pem")
if [ "$KIND" = runner ]; then
CODE=$(curl -sS -o "$WORK/verify.txt" -w '%{{http_code}}' --max-time 20 "${{CURL_CA[@]}}" \
  -X POST "$GITLAB/api/v4/runners/verify" --data-urlencode "token=$TOKEN" || true)
case "$CODE" in
  200) echo "GitLab accepts this token." ;;
  403) stop "GitLab does not know this token (403): the runner was deleted, or the token is from another runner or was copied incompletely. Create a new project runner at $PROJECT/-/settings/ci_cd and use its token (the copy button next to it)" ;;
  *) stop "could not check the token with $GITLAB (HTTP ${{CODE:-none}}): $(head -c 300 "$WORK/verify.txt" 2> /dev/null)" ;;
esac
else
  echo "A registration token (older GitLab): GitLab checks it when the runner registers."
fi

step "5. Registering the runner"
EXTRA=()
[ "$EXECUTOR" = docker ] && EXTRA=(--docker-image node:22)
if [ "$KIND" = runner ]; then
  AUTH=(--token "$TOKEN")
else
  # Older GitLab: the runner's tags and untagged setting are given here, not in GitLab.
  AUTH=(--registration-token "$TOKEN" --locked=false)
  if [ -n "$TAG" ]; then AUTH+=(--tag-list "$TAG" --run-untagged=false); else AUTH+=(--run-untagged=true); fi
fi
$SUDO gitlab-runner register --non-interactive --url "$GITLAB" "${{AUTH[@]}}" \
  --name "$NAME" --executor "$EXECUTOR" "${{EXTRA[@]}}" "${{TLS_ARGS[@]}}" \
  || stop "registering failed (see above). With a registration token, a 403 means it was reset or copied incompletely"
unset TOKEN AUTH

step "6. Checking"
$SUDO gitlab-runner verify --name "$NAME"
$SUDO gitlab-runner status || $SUDO gitlab-runner start

step "Done"
echo "Runner $NAME is registered for $PROJECT."
echo "In GitLab, Settings -> CI/CD -> Runners should show it as online."
echo "Start a build: brain sync from the brain, or Build -> Pipelines -> Run pipeline."
echo "When the pipeline passes, Deploy -> Pages shows the site's address."
"""
