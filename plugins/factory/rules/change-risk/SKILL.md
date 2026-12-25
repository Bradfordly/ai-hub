---
name: change-risk
description: How Bradfordly rates a change's risk (low, medium, high), which areas need a security review, and which changes the owner merges. Use when triaging an issue, reviewing a diff, or deciding whether a pull request can merge without the owner.
---

# Change risk

## Sensitive areas

| Area | Security review |
|---|---|
| Authentication, authorization, permissions, IAM | yes |
| Secrets and cryptography | yes |
| Input that crosses a trust boundary | yes |
| Network exposure: ports, endpoints, CORS, firewall rules | yes |
| Dependencies, added, removed or upgraded | yes |
| CI, deploy and infrastructure config | yes |
| Money | no |
| Data: migrations, deletion, a stored format | no |
| A public interface, changed so that existing callers must change | no |

A change touches an area when it alters how that area behaves. Code that sits near it, or a comment or test about it, doesn't count.

**The owner merges any change that touches a sensitive area,** and any one-way door: a change that reverting the commit doesn't undo.

## Risk

- `low`: small, local, reversible, and in tested code.
- `medium`: shared code, or behaviour users see.
- `high`: a sensitive area, a one-way door, or a wide blast radius.

Between two levels, take the higher.
