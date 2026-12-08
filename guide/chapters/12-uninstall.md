title: Uninstalling the stack

# Uninstalling the stack

This chapter removes the stack from the TrueNAS server and the workstations. You decide which data
to keep, revoke the keys while the services still run, delete the four apps and the shared network,
keep or destroy the datasets, revoke the remaining keys and tokens, undo the TrueNAS settings that
Chapter 3 made, and clean up each workstation.

Perform the tasks in the order shown. Run TrueNAS commands in **System** > **Shell** or in an SSH
session as `truenas_admin`; commands that start with `sudo` prompt for the `truenas_admin` password.

!!! caution
    Destroying the datasets deletes your documents in the `rag-docs` share, every chat and
    knowledge base of Open WebUI, the gateway's keys and usage logs, and the certificates. The
    snapshots of a dataset are destroyed with it. Decide what to keep before you start, and take the
    final backup in [Take a final backup](#take-a-final-backup).

## Before you uninstall

### Decide what to keep

Table: Data of the stack

| Dataset | Contents | Keep it when |
|---|---|---|
| `tank/ai/rag-docs` | The documents in the `rag-docs` share | The documents are yours and exist nowhere else |
| `tank/ai/appdata/pgvector` | Open WebUI's users, chats, memories, knowledge bases and vectors | You may reinstall the stack and want the chats and indexes back |
| `tank/ai/appdata/litellm-db` | LiteLLM's virtual keys, budgets and usage logs | You may reinstall and keep the keys |
| `tank/ai/appdata/open-webui`, `oikb`, `caddy` | Uploaded files, the sync history, certificates and the ACME account | Together with `pgvector` and `litellm-db` |
| The folders `llama-swap`, `benchmarks` and `pg-dumps` in `tank/ai/appdata` | The override file and configuration copy of the `coder` fallback (the internal CA's files are in `caddy`), the benchmark baselines of Chapter 9, and the database dumps | You want the measurements or the dumps |
| `tank/ai/secrets` | The four environment files `inference.env`, `rag.env`, `web.env` and `edge.env` | With the application data: the databases only open with their original passwords and keys |
| `tank/ai/models` | The four model files and the two vision projector files, about 37 GB | You will reinstall soon and want to skip the downloads |
| `tank/ai/stacks` | The clone of this repository, and `desired.toml` if you set up the drift cron job | Never needed; the release is on GitHub |

To reinstall later on kept datasets, follow the deployment chapters again with the same secrets
files. Never generate new secrets for kept data: `LITELLM_SALT_KEY`, `WEBUI_SECRET_KEY` and the
database passwords must match the data. Run the port inventory of Chapter 3 again before you install
`ai-edge` again ([Run the port inventory](#run-the-port-inventory)): another app or service may have
taken ports 80 or 443 in the meantime.

The vision projectors of `coder` and `coder-moe` are model files in `tank/ai/models` and go with
that dataset. `tools/port-inventory.sh` runs from the clone and only reads: it writes no file and
changes no setting, so it leaves nothing to remove.

### Take a final backup

#### Steps

1. Download the TrueNAS configuration file, as in
   [Back up the TrueNAS configuration](#back-up-the-truenas-configuration).

2. Dump both databases, as in the first task of Appendix A:

        sudo -v
        sudo install -d -m 0700 /mnt/tank/ai/appdata/pg-dumps
        sudo docker exec litellm-db pg_dump -U litellm -d litellm -Fc |
            sudo tee /mnt/tank/ai/appdata/pg-dumps/litellm-db.dump > /dev/null
        sudo docker exec pgvector pg_dump -U openwebui -d openwebui -Fc |
            sudo tee /mnt/tank/ai/appdata/pg-dumps/pgvector.dump > /dev/null

3. If you will destroy the datasets, copy what you want to keep off the server first, for example
   the documents and the dumps to the workstation:

        f=/tmp/las-final.tar.gz
        ssh -t truenas_admin@192.0.2.10 \
            "sudo tar -C /mnt/tank/ai -czf - rag-docs appdata/pg-dumps secrets > $f"
        scp truenas_admin@192.0.2.10:$f ~/
        ssh truenas_admin@192.0.2.10 "rm $f"

    The first line sets a shell variable on the workstation that the other commands use. `tar`
    runs as root on the server and writes the archive to its standard output, so the file in
    `/tmp` belongs to `truenas_admin`, who can copy and delete it. The archive holds the secrets
    files. Store it encrypted.

4. Verify the archive on the workstation:

        tar -tzf ~/las-final.tar.gz | head

    The listing starts with `rag-docs/`, `appdata/pg-dumps/` or `secrets/` entries.

#### Results

The TrueNAS configuration file, fresh dumps of both databases and, if you need them off the server,
the documents, dumps and secrets files are saved.

!!! warning
    The archive and the configuration file contain keys and password hashes. Keep them in encrypted
    storage, never in a repository or a shared folder.

### Stop the scheduled jobs

#### About this task

Remove the jobs that would act on the stack while you remove it: the drift check, which would
report every removed app, and the nightly database dumps, which would fail. From here on, do not run
`tools/deploy.py apply`: it creates every app that your desired-state file names and the server
lacks.

#### Steps

1. Go to **System** > **Advanced Settings**.

2. On the **Cron Jobs** card, delete the jobs `deploy.py drift`, `pg_dump litellm-db` and
   `pg_dump pgvector`, if they exist.

3. If you will destroy the datasets, go to **Data Protection** and delete the periodic snapshot
   tasks of `tank/ai/appdata`, `tank/ai/rag-docs`, `tank/ai/stacks` and `tank/ai/secrets`, and the
   replication task `ai-to-backup`. If you keep the datasets, keep the tasks.

#### Results

No job of the stack runs any more. The workstation has none to remove: the stack schedules nothing
there.

## Removing the apps

### Revoke the gateway and Open WebUI keys

#### About this task

The keys live in the databases. If you destroy `tank/ai/appdata/litellm-db` and
`tank/ai/appdata/pgvector`, they disappear with them and you can skip this task. If you keep the
datasets, delete the keys now, while the services run, so that a later reinstall does not bring
back keys that clients still hold.

#### Steps

1. On TrueNAS, delete the workstation keys by their aliases (`c4dev`, `mac` and any other alias
   you created). The command runs inside the `litellm` container and takes the master key from the
   container's own environment, so the key never appears on the command line. The Python program
   reaches the container on standard input, from the here-document that ends at `EOF`:

        sudo docker exec -i litellm python3 - <<'EOF'
        import json, os, urllib.request as u
        body = json.dumps({'key_aliases': ['c4dev', 'mac']}).encode()
        req = u.Request('http://127.0.0.1:4000/key/delete', data=body, headers={
            'Authorization': 'Bearer ' + os.environ['LITELLM_MASTER_KEY'],
            'Content-Type': 'application/json'})
        print(u.urlopen(req).read().decode())
        EOF

    The response lists the deleted keys under `deleted_keys`.

2. Delete the key of Open WebUI, whose value is in `web.env`. The key reaches the command on
   standard input, so it never appears on a command line or in the process list. The first
   command stores the Python program in the shell variable `py`; the second runs it:

        py=$(cat <<'EOF'
        import json, os, sys, urllib.request as u
        body = json.dumps({'keys': [sys.stdin.read().strip()]}).encode()
        req = u.Request('http://127.0.0.1:4000/key/delete', data=body, headers={
            'Authorization': 'Bearer ' + os.environ['LITELLM_MASTER_KEY'],
            'Content-Type': 'application/json'})
        print(u.urlopen(req).read().decode())
        EOF
        )
        sudo sed -n 's/^LITELLM_WEBUI_KEY=//p' /mnt/tank/ai/secrets/web.env |
            sudo docker exec -i litellm python3 -c "$py"

    The response lists the deleted key under `deleted_keys`.

3. In Open WebUI, sign in as the administrator and delete the service users `indexer` and
   `kb-reader` in **Admin Panel** > **Users**. Their API keys, `OIKB_TOKEN` and `KB_READER_TOKEN`,
   stop working with them.

#### Results

The kept databases hold no key that a client still uses: the workstation keys, the key of Open WebUI
and the service users are gone.

!!! note
    The `/key/delete` endpoint was not checked against LiteLLM 1.108.8 for this guide. If a deleted
    key still lists the models (test it as in [Verify a LiteLLM key](#verify-a-litellm-key)), revoke
    it in the Admin UI at `https://llm.lab.example.com/ui`, which signs in with the master key.

### Delete the apps

#### About this task

Delete the apps in the reverse order of installation: `ai-edge` first, so that nothing is reachable
from the LAN any more, then `ai-web`, `ai-rag` and `ai-inference`. `tools/deploy.py` never deletes
an app, so the apps are deleted in the web interface. Deleting a custom app stops and removes its
containers. The stack keeps no data in app volumes inside TrueNAS's `ix-apps` dataset,
so deleting an app does not delete data on the `tank/ai` datasets.

#### Steps

1. Go to **Apps** > **Installed** and select `ai-edge`.

2. Delete the app and confirm.

3. Wait until `ai-edge` has disappeared from the list.

4. Repeat steps 1 to 3 for `ai-web`, `ai-rag` and `ai-inference`, in that order.

5. Verify that no container of the stack remains:

        sudo docker ps -a --format '{{.Names}}' |
            grep -x -e llama-swap -e litellm -e litellm-db -e pgvector -e docling -e oikb \
            -e open-webui -e searxng -e mcp-hub -e caddy -e gpu-exporter

    The command prints nothing.

#### Results

The four apps are gone from **Apps** > **Installed**, and no container of the stack runs.

!!! note
    The location of the delete action on the app's page in TrueNAS 25.10.8, and the options of its
    confirmation dialog, were not verified for this guide. If the dialog offers to remove the app's
    images, you can select it; the next task removes the images otherwise.

### Remove the stack's images

#### About this task

TrueNAS keeps the pulled images in the `ix-apps` dataset after the apps are deleted. Remove the
stack's images to free the space. Docker refuses to remove an image that a container still uses,
so an image that another app shares stays.

#### Steps

1. List the images of the stack:

        sudo docker image ls --format '{{.ID}} {{.Repository}}:{{.Tag}}' |
            grep -e llama-swap -e berriai/litellm -e postgres -e pgvector -e docling-serve \
            -e oikb -e open-webui -e searxng -e local-agent-stack -e nvidia_gpu_exporter

    Check the list: `postgres` can also belong to another app.

2. Remove each image of the stack by its ID:

        sudo docker image rm <image-id>

3. If you ran the GPU test of Chapter 3 or a benchmark with `--oneoff`, check for their images too:

        sudo docker image ls | grep -E 'nvidia/cuda'

#### Results

The stack's images are removed.

### Remove the ai-net network

#### Steps

1. Check that no container is attached to the network:

        sudo docker network inspect ai-net \
            --format '{{range .Containers}}{{println .Name}}{{end}}'

    The command prints nothing. If it lists a container of another app, that app joined `ai-net`;
    move it to another network first, or keep `ai-net`.

2. Remove the network:

        sudo docker network rm ai-net

3. Verify:

        sudo docker network ls --filter name=ai-net

    The output shows only the header line.

#### Results

The `ai-net` network is gone from the Docker host.

## Removing the data

### Keep the datasets

If you keep the datasets, do nothing more with them. They stay on the pool with their snapshots,
and the SMB share `rag-docs` keeps working. Keep `tank/ai/secrets` restricted to root (mode 0700).
Continue with [Revoking keys and tokens](#revoking-keys-and-tokens).

### Destroy the datasets

#### Prerequisites

- The final backup is complete and copied off the server, if you need it.
- The apps are deleted and the periodic snapshot and replication tasks of the datasets are removed.

#### About this task

Delete the `rag-docs` share first, so that TrueNAS has no share that points at a dataset that no
longer exists, then delete the parent dataset `tank/ai` with all of its children. To keep one
dataset, such as `tank/ai/rag-docs`, delete the other children one by one instead of the parent.

!!! caution
    Deleting a dataset destroys its data and all of its snapshots. It cannot be undone. A replica
    on another pool or system (Appendix A) is not affected; delete it there separately if you want
    it gone too.

#### Steps

1. Go to **Shares** > **Windows (SMB) Shares**, delete the `rag-docs` share and confirm.

2. If no other share uses SMB, go to **System** > **Services**, turn off **Start Automatically** on
   the **SMB** row, and stop the service.

3. Go to **Datasets** and select `tank/ai`.

4. Delete the dataset. TrueNAS lists the child datasets and asks you to type the dataset's name to
   confirm; type it and confirm.

5. Verify in **System** > **Shell**:

        sudo zfs list -r tank/ai

    The output reports that the dataset does not exist.

#### Results

The stack's data is gone from the pool.

!!! note
    The labels of the delete actions for shares and datasets in TrueNAS 25.10.8 were not verified
    for this guide.

## Revoking keys and tokens

### Revoke the TrueNAS API keys and deploy users

#### Steps

1. Go to **Credentials** > **Users** and select `deploy-apply`.

2. On the **Access** card, open **View API Keys** and delete the key `deploy-apply-c4dev`.

3. Repeat steps 1 and 2 for `deploy-read` and its key `deploy-read-c4dev`.

4. Delete the users `deploy-apply` and `deploy-read` in **Credentials** > **Users**.

5. If you created an SMB user only for the `rag-docs` share, delete it as well.

6. On the workstation, delete the key files and the connection settings:

        rm -f ~/.config/local-agent-stack/truenas-read.key \
            ~/.config/local-agent-stack/truenas-apply.key \
            ~/.config/local-agent-stack/truenas.toml \
            ~/.config/local-agent-stack/truenas-ca.pem

7. Verify on the workstation:

        ls ~/.config/local-agent-stack/

    The listing shows no `truenas-*` file.

#### Results

No API key of the stack exists any more on the server or the workstation.

### Revoke the DNS provider token and records

#### Steps

1. In the Cloudflare dashboard, open the list of API tokens of your profile and delete the token
   you created for Caddy. For another provider, revoke the credentials listed in
   `DNS_PROVIDER_TOKEN` (and `DNS_PROVIDER_KEY_ID`, `DNS_PROVIDER_CONSUMER_KEY` where used) in that
   provider's console.

2. In the DNS zone of your domain at the provider, check for leftover TXT records named
   `_acme-challenge` and delete them. Caddy normally removes them after each challenge.

3. If you added a marker TXT record at the lab domain because the zone has a wildcard
   ([Check the public zone](#check-the-public-zone)), delete it on the same records page.

4. In your local DNS server or router, delete the records of `chat`, `llm`, `models`, `mcp` and
   `search` under your domain. On a UniFi gateway, go to **Settings** > **Policy Table** in the
   UniFi Network application and delete the five DNS policies of type **Host (A)**, or, for the
   variant with aliases, the five **Alias (CNAME)** policies and the **Host (A)** policy of
   `edge.lab.example.com`.

5. On a UniFi gateway, also delete the **Alias (CNAME)** policy of `use-application-dns.net`, if you
   added it ([Turn off Firefox's automatic DNS over HTTPS](#turn-off-firefoxs-automatic-dns-over-https)):
   without it, Firefox may turn on DNS over HTTPS by itself again, which no longer matters for the
   stack. The fixed IP address of the TrueNAS server and the **Source** of your Content Filter
   policies can stay as they are.

6. If a browser has `lab.example.com` under **Manage exceptions** of its DNS over HTTPS settings,
   remove the entry.

7. Verify on the workstation:

        getent hosts chat.lab.example.com
        dig +short @192.0.2.1 chat.lab.example.com A

    Both commands print nothing; `192.0.2.1` is the address of your gateway or local DNS server.

#### Results

The DNS provider token no longer works, the public zone holds no record of the stack, and the lab
host names no longer resolve.

!!! note
    The Cloudflare dashboard labels were not verified for this guide, and the UniFi path is assumed
    for UniFi Network 10.6 and 11.0, as in Chapter 5; the label of the delete action on a DNS policy
    was not verified. Certificates that Caddy obtained stay valid until they expire; with the private
    keys gone from the `caddy` dataset, nobody can use them.

### Remove SSH keys

#### Steps

1. If the workstation no longer needs shell access to TrueNAS, go to **Credentials** > **Users**,
   edit `truenas_admin`, remove the workstation's line from **Public SSH Key**, and click **Save**.

2. If no other task needs SSH, go to **System** > **Services**, turn off **Start Automatically** on
   the **SSH** row and stop the service. Keep it running if you administer TrueNAS over SSH.

3. On each host that the SSH tool reached, remove the agent key's line from the `authorized_keys`
   file of the `agent` user (the line that starts with `restrict,from="192.0.2.20"` and ends with
   `agent@c4dev`), and delete the `agent` user if you created it only for the tool.

4. On the workstation, delete the agent's key pair:

        rm -f ~/.ssh/agent_ed25519 ~/.ssh/agent_ed25519.pub

5. Verify on the workstation:

        ls ~/.ssh/agent_ed25519* 2>/dev/null

    The command prints nothing.

#### Results

The agent's key exists nowhere, and the workstation reaches TrueNAS over SSH only if you kept its
key on purpose.

## Restoring TrueNAS settings

These tasks undo the settings of Chapter 3. Keep any setting that another app or workload still
needs, such as the NVIDIA driver for another GPU app.

### Remove the GPU persistence mode task

#### About this task

Chapter 3 created a Post Init task with the description `GPU persistence mode`, which sets
persistence mode and the power limit at every boot and writes what it did to `/var/log/gpu.log`.
Delete the task and its log.

The program in step 1 finds the task the same way as Chapter 3 does: the Post Init command task
with the description `GPU persistence mode`, or, when there is none, every Post Init command task
whose command contains `nvidia`, such as a task set up from an earlier release of this guide. It
only lists what it finds; it changes nothing. No line of it depends on its indentation, so a copy
from the PDF that drops the leading spaces still works. If a copy is damaged in another way, it
stops with a Python error; copy the block again.

You can delete the task in the web interface instead: on the **Init/Shutdown Scripts** card of
**System** > **Advanced Settings**, delete the entry `GPU persistence mode`, then continue with
step 3.

#### Steps

1. In **System** > **Shell**, list the task. Copy the whole block, from the first line to `EOF`:

        sudo python3 - <<'EOF'
        import json, subprocess
        q = subprocess.run(["midclt", "call", "initshutdownscript.query"],
        check=True, capture_output=True, text=True).stdout
        ts = sorted(json.loads(q), key=lambda t: t["id"])
        ts = [t for t in ts if (t.get("when"), t.get("type")) == ("POSTINIT", "COMMAND")]
        mine = [t for t in ts if t.get("comment") == "GPU persistence mode"]
        mine = mine or [t for t in ts if "nvidia" in (t.get("command") or "")]
        print("\n".join(str(t["id"]) + " " + repr(t.get("comment")) + " "
        + (t.get("command") or "")[:40] for t in mine) or "No task found")
        EOF

    The program prints one line for each task it finds: the ID, the description and the first 40
    characters of the command, for example:

        5 'GPU persistence mode' i=0;until timeout 10 nvidia-smi -L||[ $i

    `No task found` means that no such task exists; continue with step 3. A line whose
    description is not `GPU persistence mode` is a Post Init task that calls the NVIDIA tools;
    check in the **Init/Shutdown Scripts** card that it is a copy of this guide's task before you
    delete it.

2. Delete each task that step 1 listed, replacing `<id>` with its ID:

        sudo midclt call initshutdownscript.delete <id>

    The command prints `true`.

3. Delete the log file of the task:

        sudo rm -f /var/log/gpu.log

4. Verify that the task is gone: run the program of step 1 again.

    The output is `No task found`.

    Persistence mode and any power limit stay in effect until the next restart, then return to the
    defaults.

#### Results

The task no longer runs at boot. [Restart and verify the server](#restart-and-verify-the-server)
confirms it after the restart.

### Remove the ARC tunable

#### Steps

1. Go to **System** > **Advanced Settings**.

2. On the **Sysctl** card, delete the entry `zfs_arc_max`.

    The cap is lifted at the next restart.

#### Results

The tunable is gone from the configuration. [Restart and verify the server](#restart-and-verify-the-server)
confirms that the cap is lifted.

### Turn off the NVIDIA driver

#### About this task

Turn off the driver only if no other app on the server uses the GPU. Saving the setting restarts
Docker, and every installed app restarts with it.

#### Steps

1. Go to **Apps** > **Installed** and click **Configuration** > **Settings**.

2. Clear **Install NVIDIA Drivers** and click **Save**.

3. Verify:

        midclt call docker.config

    The output contains `"nvidia": false`.

#### Results

The Apps service runs without the NVIDIA driver.

### Return the web interface to ports 80 and 443

#### About this task

This task is optional, and only for a server whose web interface you moved off ports 80 and 443
for the stack in [Change the web interface ports](#change-the-web-interface-ports). If the web
interface already used other ports before the stack, such as 444 in this guide's examples, leave
them. Ports 80 and 443 are free again now that `caddy` is gone.

#### Steps

1. Check that nothing else took ports 80 and 443:

        sh /mnt/tank/ai/stacks/local-agent-stack/tools/port-inventory.sh

    The three lines of **Ports the stack needs on this server** read `free`. If you already
    destroyed `tank/ai/stacks`, which holds the script, run the following command instead:

        sudo ss -Hltn '( sport = :80 or sport = :443 )'

    It prints nothing when no program listens on TCP port 80 or 443.

2. Go to **System** > **General Settings**, and on the **GUI** card click **Settings**.

3. Set **Web Interface HTTP Port** to `80` and **Web Interface HTTPS Port** to `443`, and click
   **Save**.

4. In the **Restart Web Service** dialog, select **Confirm** and click **Continue**.

5. Open `https://192.0.2.10` and update your bookmarks.

    The TrueNAS sign-in page opens.

#### Results

The web interface answers on ports 80 and 443 again.

### Remove the stack's files from the truenas_admin home

#### About this task

Some tasks of this guide leave files in the home directory of `truenas_admin`, which the datasets of
the stack do not hold: the diagnostics of Chapter 11 and the root certificate exported in
Appendix D.

#### Steps

1. In **System** > **Shell**, delete them:

        rm -rf ~/diag-* ~/caddy-root.crt

2. Verify:

        ls -d ~/diag-* ~/caddy-root.crt 2>/dev/null

    The command prints nothing.

#### Results

The home directory of `truenas_admin` holds no file of the stack.

### Restart and verify the server

#### Steps

1. In the top toolbar, click the power icon, click **Restart**, and confirm.

2. After the restart, check the ARC cap:

        cat /sys/module/zfs/parameters/zfs_arc_max

    The output is no longer `12884901888` (or the value you set).

3. Check that the tunable and the cron jobs are gone: the **Sysctl** and **Cron Jobs** cards of
   **System** > **Advanced Settings** list no entry of the stack.

4. Check that the GPU persistence mode task is gone and did not run at this boot. Run the
   program of step 1 of
   [Remove the GPU persistence mode task](#remove-the-gpu-persistence-mode-task) again, then
   check for the log file:

        sudo ls /var/log/gpu.log

    The program prints `No task found`, and `ls` reports that the file does not exist. The
    **Init/Shutdown Scripts** card of **System** > **Advanced Settings** lists no entry of the
    stack.

5. Check persistence mode, if the NVIDIA driver is still on:

        nvidia-smi -q | grep -i 'persistence mode'

    The line reads `Disabled`.

#### Results

The server runs without the settings of Chapter 3 that you removed.

## Cleaning up the workstation

`clients/install.sh` has no uninstall option. The tasks below remove what it created, the
`deploy.py` environment, the check tools of `tools/setup-checks.sh` and their links, the stack's
entries in your projects, and the stack's files on the workstation. Repeat them on every
workstation that ran the clients, such as the Mac.

### Remove OpenCode and the links

#### Steps

1. Remove the links that `clients/install.sh` created in the OpenCode configuration directory:

        find ~/.config/opencode -type l -lname "$HOME/local-agent-stack/clients/*" \
            -print -delete

    The command prints each link it removes: `opencode.jsonc`, the four agents, the four commands
    and `plugins/guard.ts`. If your clone is elsewhere, use its path in the pattern.

2. Restore any file of yours that the script kept, if you want it back. The script kept them as
   `<name>.bak.<time>`:

        find ~/.config/opencode -name '*.bak.*'

3. Remove the launchers:

        rm -f ~/.local/bin/ssh-mcp-stdio ~/.local/bin/claude-local

4. Remove the OpenCode binary that the script installed, with the copies it kept:

        rm -f ~/.opencode/bin/opencode ~/.opencode/bin/opencode.bak.*

    If you use OpenCode for other work, keep the binary and remove only the links.

5. If you ran `tools/setup-checks.sh` (Chapter 8), remove the links it created in `~/.local/bin`
   for the check tools. They point into its tool directory, which the next step deletes:

        find ~/.local/bin -maxdepth 1 -type l \
            -lname '*/local-agent-stack/check-tools/*' -print -delete

    The command prints each link it removes, for example `ruff`, `zizmor`, `yamllint`,
    `pymarkdown`, `actionlint` and `gitleaks`, and `shellcheck` if no other `shellcheck` was
    installed. The script never replaced a command of another program, so nothing else is removed.
    If you set `LAS_TOOLS_DIR`, use that directory's path in the pattern instead.

6. Remove ssh-mcp, the `deploy.py` environment and the check tools with their virtual environment,
   and the cache of the `python` check:

        rm -rf ~/.local/share/local-agent-stack ~/.cache/local-agent-stack

    If you set `LAS_TOOLS_DIR`, delete that directory too; if you set `XDG_DATA_HOME` or
    `XDG_CACHE_HOME`, delete the `local-agent-stack` directories there.

7. Remove the SSH tool's policy file and its audit log:

        rm -rf ~/.config/ssh-mcp ~/.local/share/ssh-mcp

    On macOS, the policy file is in `~/Library/Application Support/ssh-mcp/`.

8. If you installed the Docker client and the Compose plugin only for `deploy.py`
   ([Install the TrueNAS API client on the workstation](#install-the-truenas-api-client-on-the-workstation)),
   remove them and Docker's apt repository:

        sudo apt remove docker-ce-cli docker-compose-plugin
        sudo rm /etc/apt/sources.list.d/docker.sources /etc/apt/keyrings/docker.asc
        sudo apt update

    Keep them if another program on the workstation uses Docker.

#### Results

OpenCode's links to the clone, the launchers, the check tools and their links, ssh-mcp, the
`deploy.py` environment and the SSH tool's policy are gone.

### Remove the shell profile block

#### About this task

`clients/install.sh` added a marked block to `~/.bashrc`, `~/.zshrc` or `~/.profile`, depending on
your shell. It loads `client.env` into every shell and puts the OpenCode and launcher directories
on `PATH`. The block reads:

{{ include clients/install.sh lines=346-356 }}

#### Steps

1. Open the profile file in a text editor and delete every line from
   `# >>> local-agent-stack (clients/install.sh) >>>` to `# <<< local-agent-stack <<<`,
   both included.

2. Verify that the block is gone:

        grep -n 'local-agent-stack' ~/.bashrc ~/.zshrc ~/.profile 2>/dev/null

    The command prints nothing.

3. Open a new terminal.

#### Results

New shells no longer load `client.env` or add the stack's directories to `PATH`.

### Remove the stack's entries from your projects

#### About this task

Chapters 7 and 8 have you add files to your own projects that refer to the stack: `.mcp.json` for
the hub tools in Claude Code, the `ssh` entry in a project's `opencode.jsonc`, and the memory files
`AGENTS.md` and `CLAUDE.md`. Without the stack, the first two point at servers that no longer
exist. The memory files hold your project's rules and work without the stack; keep them.

#### Steps

1. In each project that used the hub tools with Claude Code, delete `.mcp.json`, or remove its
   `searxng`, `fetch` and `kb` entries if it holds other servers too. Remove the `.mcp.json` line
   from the project's `.gitignore` if you added it only for this file.

2. In each project that enabled the SSH tool, remove the `ssh` entry under `mcp.servers` from the
   project's `opencode.jsonc`, or delete the file if it held only that entry.

3. Verify in each project:

        grep -rl -e 'mcp.lab.example.com' -e 'ssh-mcp-stdio' \
            --include=.mcp.json --include=opencode.jsonc .

    Replace `lab.example.com` with your domain. The command prints nothing.

#### Results

No project refers to the hub or to the SSH tool any more.

### Remove the stack's files from the workstation

#### Steps

1. Delete the client settings, the copies of the server's secrets files and your desired-state
   file:

        rm -rf ~/.config/local-agent-stack

    This removes `client.env` with your gateway key and hub token (and the `EVAL_KB_ID` and
    `EVAL_KB_KEY` lines, if you left them there), `desired.toml`, and
    `~/.config/local-agent-stack/secrets/` with the copies of the four environment files and the
    stored workstation keys `litellm-c4dev.key` and `litellm-mac.key`.

2. Delete the release downloads and the diagnostics of Chapter 11, if you created them: the
   workstation's `~/diag-*` files, and the server's `diag-<date>.tar.gz` with its unpacked
   directory, wherever you copied them:

        rm -rf ~/releases ~/diag-*

3. Delete the clone of the repository, after you saved any work in it. Your evaluation results
   and baselines of Chapter 9 are in its `evals/results/` and `evals/baselines/` directories; copy
   them elsewhere first if you want to keep them:

        rm -rf ~/local-agent-stack

4. If you kept raw model answers with `--save-responses`, delete that directory too, for example:

        rm -rf /tmp/eval-responses

5. Keep `~/las-final.tar.gz` from [Take a final backup](#take-a-final-backup) only in encrypted
   storage. It holds the secrets files; delete the copy in your home directory once it is stored
   there:

        rm -f ~/las-final.tar.gz

#### Results

The workstation holds no setting, key, copy of a secrets file, clone or download of the stack.

### Remove the internal root certificate

#### About this task

Only for the internal CA of Appendix D: remove the Caddy root certificate from every client that
trusts it. Its private key was destroyed with the `caddy` dataset; if you kept that dataset, the
root still works for anyone who holds a copy of `root.key`.

#### Steps

1. On Ubuntu:

        sudo rm /usr/local/share/ca-certificates/caddy-local-root.crt
        sudo update-ca-certificates --fresh

2. On macOS:

        sudo security delete-certificate -c "Caddy Local Authority" \
            /Library/Keychains/System.keychain

3. On Windows, in Command Prompt as administrator; the certificate's subject starts with
   `Caddy Local Authority`:

        certutil -delstore ROOT "Caddy Local Authority - <year> ECC Root"

4. In Firefox, delete the certificate under **Privacy & Security** > **Certificates** > **View
   Certificates** > **Authorities**, and remove any `NODE_EXTRA_CA_CERTS` or `REQUESTS_CA_BUNDLE`
   setting that names the file outside `client.env`.

5. Delete the copies of the certificate file:

        rm -f ~/caddy-root.crt

6. On Ubuntu, verify that the system store no longer lists the root:

        ls /etc/ssl/certs | grep -i caddy

    The command prints nothing.

#### Results

No client trusts the stack's internal root any more.

### Verify the workstation cleanup

#### Steps

1. In a new terminal, check that the commands are gone:

        command -v opencode claude-local ssh-mcp-stdio

    The command prints nothing.

2. Check that no link into the old clone or the removed tool directory remains:

        find ~/.config/opencode ~/.local/bin -xtype l

    The command prints nothing. A broken link of another program can appear here too; check
    where it points with `ls -l` before you delete it.

3. Check that the stack's directories are gone:

        ls -d ~/.config/local-agent-stack ~/.local/share/local-agent-stack \
            ~/.cache/local-agent-stack ~/local-agent-stack 2>/dev/null

    The command prints nothing.

4. Check that no variable of the stack is set:

        env | grep -E '^(LAB_DOMAIN|LOCAL_LLM_KEY|MCP_HUB_TOKEN|EVAL_KB_ID|EVAL_KB_KEY)='

    The command prints nothing.

#### Results

The workstation holds nothing of the stack: no binary, link, setting, key or scheduled job.
