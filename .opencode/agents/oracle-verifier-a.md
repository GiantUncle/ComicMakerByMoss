---
description: 소설 검증자 A
mode: subagent
model: opencode-go/beam-contributor
permissions:
  - action: edit
    resource: "*"
    effect: deny
  - action: edit
    resource: "TEMP/*"
    effect: allow
  - action: edit
    resource: "*보고*.txt"
    effect: allow
  - action: edit
    resource: "*독자검증.txt"
    effect: allow
  - action: edit
    resource: "*검증*.md"
    effect: allow
  - action: edit
    resource: "*보고*.md"
    effect: allow
  - action: execute
    resource: "*"
    effect: allow
---
