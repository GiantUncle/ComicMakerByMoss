---
description: 소설 검증자 C
mode: subagent
model: opencode-go/subq-savant-1.4-free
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
