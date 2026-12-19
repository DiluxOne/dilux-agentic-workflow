# Spec: a tiny project

## Spec: approach

Prose.

#### Facts checked

- FACT-01 quote supports: C1
  file: app/main.py
  line: 6
  text: `def main(argv=None):`

```
## Not a heading
```

- FACT-02 absent supports: C2
  text: `print(`
  in: app/
  control: `LOG.info(`

## Spec: files

- FACT-03 quote supports: C1
  file: app/main.py
  line: 1
  text: `not in the section`
