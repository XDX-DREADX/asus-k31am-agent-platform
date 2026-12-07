---
name: "Head Control — Precision Ops"
description: "High-contrast dark-mode developer utility design system inspired by Linear and Tailscale Admin for personal server and autonomous agent orchestration."
---

## Overview

Head Control — Precision Ops is a minimalist, high-contrast light-mode technical control system inspired by Linear Light and Tailscale Admin. It pairs a soft off-white canvas (`#F8FAFC`) and pure white elevated cards (`#FFFFFF`) with crisp `1px` borders (`#E2E8F0`), royal blue primary accents (`#2563EB`), and strict semantic status hues so system health, execution logs, and approval gates read at a glance.

## Colors

The palette anchors on `#F8FAFC` as the primary canvas, `#FFFFFF` for elevated cards, and `#E2E8F0` for 1px structural borders, with `#0F172A` primary text and `#64748B` secondary text. Royal blue (`#2563EB`) marks active navigation, primary actions, and focus states. Semantic status colors are reserved strictly for operational states: emerald (`#10B981`) for clean/healthy/approve states, amber (`#F59E0B`) for quota warnings and pending states, and red (`#EF4444`) for halts and errors.

```yaml
colors:
  surface: "#F8FAFC"
  on-surface: "#0F172A"
  surface-elevated: "#FFFFFF"
  on-surface-elevated: "#0F172A"
  surface-subtle: "#F8FAFC"
  on-surface-subtle: "#334155"
  surface-hover: "#F1F5F9"
  on-surface-hover: "#0F172A"
  surface-terminal: "#F8FAFC"
  on-surface-terminal: "#0F172A"
  on-surface-muted: "#64748B"
  border-subtle: "#E2E8F0"
  border-strong: "#CBD5E1"
  primary: "#2563EB"
  on-primary: "#FFFFFF"
  primary-container: "#DBEAFE"
  on-primary-container: "#1E40AF"
  healthy: "#10B981"
  on-healthy: "#022C22"
  healthy-container: "#D1FAE5"
  on-healthy-container: "#065F46"
  warning: "#F59E0B"
  on-warning: "#2A1700"
  warning-container: "#FEF3C7"
  on-warning-container: "#92400E"
  halt: "#EF4444"
  on-halt: "#3C0909"
  halt-container: "#FEE2E2"
  on-halt-container: "#991B1B"
```

## Typography

A technical triad pairs **Alata** for crisp geometric headings, **Instrument Sans** for compact high-legibility UI controls and body copy, and **Source Code Pro** for execution logs, filesystem paths, SHA-256 hashes, and tabular telemetry. All numeric metrics, percentages, and timestamps use `tabular-nums`.

```yaml
typography:
  headline-lg:
    fontFamily: "Alata"
    fontSize: 22px
    fontWeight: 400
    lineHeight: 28px
    letterSpacing: -0.25px
  headline-md:
    fontFamily: "Alata"
    fontSize: 16px
    fontWeight: 400
    lineHeight: 22px
    letterSpacing: -0.1px
  title-md:
    fontFamily: "Instrument Sans"
    fontSize: 14px
    fontWeight: 600
    lineHeight: 20px
    letterSpacing: 0px
  body-md:
    fontFamily: "Instrument Sans"
    fontSize: 14px
    fontWeight: 400
    lineHeight: 20px
    letterSpacing: 0px
  body-sm:
    fontFamily: "Instrument Sans"
    fontSize: 13px
    fontWeight: 400
    lineHeight: 18px
    letterSpacing: 0px
  label-lg:
    fontFamily: "Instrument Sans"
    fontSize: 13px
    fontWeight: 500
    lineHeight: 18px
    letterSpacing: 0px
  label-md:
    fontFamily: "Instrument Sans"
    fontSize: 12px
    fontWeight: 500
    lineHeight: 16px
    letterSpacing: 0.1px
  label-sm:
    fontFamily: "Instrument Sans"
    fontSize: 11px
    fontWeight: 600
    lineHeight: 14px
    letterSpacing: 0.3px
  mono-md:
    fontFamily: "Source Code Pro"
    fontSize: 13px
    fontWeight: 400
    lineHeight: 20px
    letterSpacing: 0px
  mono-sm:
    fontFamily: "Source Code Pro"
    fontSize: 12px
    fontWeight: 500
    lineHeight: 16px
    letterSpacing: 0px
```

## Layout & Spacing

Desktop-first fluid workspace with a fixed `240px` left navigation sidebar and a structured multi-panel main canvas. On narrow viewports below `1024px`, the sidebar collapses behind a top bar toggle and multi-column grids stack vertically. A strict `4px`/`8px` spacing scale governs all internal card padding (`16px`–`20px`) and panel gutters (`16px`).

```yaml
spacing:
  gutter-xs: 4px
  gutter-sm: 8px
  gutter-md: 12px
  gutter-lg: 16px
  gutter-xl: 24px
  section: 32px
  page-margin: 24px
```

## Elevation & Depth

Flat tonal layering with crisp `1px` borders (`#E2E8F0`) replaces heavy drop shadows. Hierarchy is established by stepping from the `#F8FAFC` base canvas and terminal wells to `#FFFFFF` elevated cards and `#F1F5F9` interactive hover states. No glassmorphism or backdrop blur is used.

## Shapes

Controlled, sharp-edged technical geometry: `6px` default radius for buttons, inputs, and segmented controls; `8px` for elevated cards and terminal containers; `4px` for inline code tags and small badges; and `9999px` for status pills and toggle switches.

```yaml
rounded:
  sm: 4px
  DEFAULT: 6px
  md: 8px
  lg: 12px
  full: 9999px
```

## Motion & Micro-interaction

Motion is crisp and immediate. Interactive state transitions (button hovers, toggle switches, segmented controls) complete in `100ms` so the control plane feels responsive without decorative lag. No looping animations except subtle terminal cursor or active-job indicator.

```yaml
motion:
  state-change:
    duration: 100ms
    delay: 0ms
    timingFunction: ease-out
  surface-enter:
    duration: 180ms
    delay: 0ms
    timingFunction: cubic-bezier(0.2, 0, 0, 1)
```

## Voice & Content Strategy

Terse, unambiguous, engineering-grade copy. Use sentence case for labels and headings, exact filesystem paths (`implementation_plan.md`, `transcript.jsonl`), and hardware identifiers (`ASUS K31AM-J`, `Celeron J1800`). Action buttons name the exact operation (`Approve & Execute`, `Pull & Re-Scaffold`, `Hold Shutdown`).

## Components

Component implementations live as individual HTML sticker sheet files in
`components/`. Each file contains the canonical, styled HTML components with
`<!-- COMPONENT: name -->` comment markers. Read each file before use.

- **Badge** → `@components/badge.html` — `badge-numeric`, `badge-dot`
- **Button** → `@components/button.html` — `button-primary`, `button-icon`, `button-with-icon`
- **Card** → `@components/card.html` — `card-elevated`, `card-action`, `card-interactive`, `card-interactive-2`
- **Toggle** → `@components/toggle.html` — `toggle-standard`, `toggle-label`, `toggle-description`
