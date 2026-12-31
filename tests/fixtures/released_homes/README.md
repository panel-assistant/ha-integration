# Homes that released versions left behind

Each file here is one home: the `files` a released Panel Assistant wrote on Home Assistant 2026.8.3, their `origin` (which code wrote them), and what was `seen` (what the owner saw at the end). `apps/` holds what each released app says when it connects. `tests/property/test_upgrade_from_released.py` starts today's version on them.

To make one again, with the oldest supported Home Assistant's test environment, from the repository root:

```sh
mkdir -p released-src/1.0.12
git archive 1.0.12 custom_components | tar x -C released-src/1.0.12
python -m tests.property.old_home_generator 1.0.12
```

Do not commit `released-src`. No file here may hold a private key or a token: the generator leaves them out, and keeps every archive as the text inside it.
