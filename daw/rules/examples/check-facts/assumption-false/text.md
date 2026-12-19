# Spec: a tiny project

What the change does, in prose.

## Facts about the code

- FACT-01 quote supports: C1
  file: app/main.py
  line: 6
  text: `def main(argv=None):`
- ASSUME-01 confirmed fact: FACT-01 supports: C5
  text: `main takes an argv`
- ASSUME-02 false supports: C5
  text: `main reads the environment`
- ASSUME-03 unverified supports: C5
  text: `the caller always passes argv`

## Spec: files

- app/main.py
