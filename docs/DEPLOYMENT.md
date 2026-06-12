# VPS CI/CD Deployment

This project deploys from GitHub Actions to a VPS whenever `master` is pushed.

## One-time VPS setup

On the VPS, clone or create the target directory, then run:

```bash
sudo apt update
sudo apt install -y python3 python3-pip python3-venv python3-dev build-essential libffi-dev ffmpeg libopus0 libopus-dev git rsync nodejs npm
sudo npm install -g pm2
```

Create the bot environment file on the VPS:

```bash
mkdir -p /home/YOUR_USER/mushBot
nano /home/YOUR_USER/mushBot/.env
```

At minimum, `.env` needs:

```dotenv
DISCORD_TOKEN=your_discord_bot_token
```

The workflow does not upload `.env`, runtime JSON data, logs, or local speech models. Those stay on the VPS.

## GitHub repository secrets

Add these in GitHub: `Settings` -> `Secrets and variables` -> `Actions`.

Required:

- `VPS_HOST`: VPS IP address or hostname.
- `VPS_USER`: SSH user on the VPS.
- `VPS_SSH_KEY`: private key that can SSH into the VPS.

Optional:

- `VPS_PORT`: SSH port. Defaults to `22`.
- `VPS_DEPLOY_PATH`: remote app path. Defaults to `/home/<VPS_USER>/mushBot`.
- `PM2_APP_NAME`: PM2 process name. Defaults to `mushbot`.

## SSH key setup

Create a deploy key on your machine:

```bash
ssh-keygen -t ed25519 -C "github-actions-mushbot" -f ~/.ssh/mushbot_github_actions
```

Add the public key to the VPS user's `authorized_keys`:

```bash
ssh-copy-id -i ~/.ssh/mushbot_github_actions.pub YOUR_USER@YOUR_VPS_HOST
```

Paste the private key from `~/.ssh/mushbot_github_actions` into the GitHub secret `VPS_SSH_KEY`.

## What happens on push

1. GitHub Actions installs dependencies and compiles the source tree.
2. If tests pass, the repository is synced to the VPS with `rsync`.
3. `scripts/deploy_remote.sh` recreates `.venv`, installs `src/requirements.txt`, starts or restarts the PM2 process, and saves the PM2 process list.

You can also deploy manually from the GitHub Actions tab with `Run workflow`.
