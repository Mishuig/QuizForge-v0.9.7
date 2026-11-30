# Contributing to QuizForge

## GitHub Flow

We use [GitHub Flow](https://docs.github.com/en/get-started/quickstart/github-flow) for development.

### Branches

| Branch | Purpose |
|--------|---------|
| `main` | Stable, always deployable |
| `feature/*` | New features |
| `fix/*` | Bug fixes |

### Workflow

```
1. Create branch from main
   git checkout -b feature/my-feature main

2. Make changes and commit
   git commit -m "feat: add my feature"

3. Push and open PR
   git push -u origin feature/my-feature

4. Review and merge to main

5. Delete feature branch
```

### Commit Messages (Conventional Commits)

| Type | Version bump |
|------|--------------|
| `feat:` | MINOR (0.9.7 → 0.10.0) |
| `fix:` | PATCH (0.9.7 → 0.9.8) |
| `feat!:` | MAJOR (0.9.7 → 1.0.0) |
| `docs:`, `style:`, `refactor:`, `test:`, `chore:` | No bump |

### Releases

- Tags are created automatically on merge to `main`
- Format: `v{major}.{minor}.{patch}`
- Releases include portable builds

### Stable Branches

| Branch | Description |
|--------|-------------|
| `stable-v0.9.7` | Last stable release |
