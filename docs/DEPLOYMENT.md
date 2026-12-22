# VPS CI/CD Deployment

This project deploys from GitHub Actions to a VPS whenever `main` is pushed.
The VPS runs the bot with PM2.

## VPS setup

The deployment can install missing packages automatically on Debian/Ubuntu when `VPS_USER` is `root` or has passwordless sudo. If you prefer to set the VPS up manually, run:

```bash
sudo apt update
sudo apt install -y python3 python3-pip python3-venv python3-dev build-essential libffi-dev ffmpeg libopus0 libopus-dev git rsync nodejs npm
sudo npm install -g pm2
```

The workflow writes `/home/<VPS_USER>/mushBot/.env` from GitHub Secrets on every deployment. Runtime data, local speech models, and daily news images (`assets/news_images/`) stay on the VPS and are not stored in this repository.

## GitHub repository secrets

Add these in GitHub: `Settings` -> `Secrets and variables` -> `Actions`.

Required:

- `VPS_HOST`: VPS IP address or hostname.
- `VPS_USER`: SSH user on the VPS.
- `VPS_SSH_KEY`: private key that can SSH into the VPS.
- `DISCORD_TOKEN`: Discord bot token.

Optional but recommended:

- `MONGODB_URI`: MongoDB connection string. Required for persistent chronicles, long-term memories, knowledge entries, and sessions.
- `DEEPSEEK_API_KEY`: Enables LLM features.
- `ADMIN_USER_ID`: Discord user ID that gets bot admin privileges.
- `VISION_API_KEY`: Enables image description features.

Optional environment variables:

- `AUTO_APPROVE_LOW_RISK`
- `BRAIN_MODE`
- `BRAIN_SHADOW_COMPARISON_PATH`
- `SEARCH_ACTION_ENABLED`
- `VISION_MODEL`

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
2. If validation passes, the repository is synced to the VPS with `rsync`.
3. The workflow writes `.env` on the VPS from GitHub Secrets.
4. `scripts/deploy_remote.sh` recreates `.venv`, installs `src/requirements.txt`, and starts or restarts the `mushbot` PM2 process.

You can also deploy manually from the GitHub Actions tab with `Run workflow`.
