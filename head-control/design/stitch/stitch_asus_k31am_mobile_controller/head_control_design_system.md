---
name: "Head Control — ASUS K31AM-J"
description: "Dark-mode developer utility design system for remote workstation orchestration, job approval, and hardware telemetry on Android."
---

## Overview

**Head Control** is a minimalist light-mode developer utility inspired by Linear Light and Tailscale Admin for remotely supervising an ASUS K31AM-J workstation and AG Fleet nodes from an Android phone. The interface pairs a soft off-white canvas (`#F8FAFC`) with pure white elevated cards (`#FFFFFF`), crisp 1px borders (`#E2E8F0`), deep slate typography (`#0F172A`), and a royal blue (`#2563EB`) primary accent. Every screen prioritizes thumb-friendly ergonomics, instant status scannability, and zero visual noise.

## Colors

The palette uses a soft off-white canvas (`#F8FAFC`) and pure white cards (`#FFFFFF`) separated by crisp 1px borders (`#E2E8F0`). **Royal Blue** (`#2563EB`) drives primary actions and active states, while emerald (`#10B981`), amber (`#F59E0B`), and red (`#EF4444` / `#DC2626`) semantic roles communicate system health, warnings, and destructive power controls.

```yaml
colors:
  royal-blue: "#2563EB"
  off-white: "#F8FAFC"
  card-white: "#FFFFFF"
  border-slate: "#E2E8F0"
  muted-slate: "#64748B"
  primary: "#2563EB"
  on-primary: "#FFFFFF"
  primary-container: "#DBEAFE"
  on-primary-container: "#1E3A8A"
  surface: "#F8FAFC"
  on-surface: "#0F172A"
  surface-container-low: "#F8FAFC"
  surface-container: "#FFFFFF"
  surface-container-high: "#F1F5F9"
  on-surface-variant: "#475569"
  outline: "#E2E8F0"
  outline-variant: "#CBD5E1"
  success: "#10B981"
  on-success: "#002113"
  success-container: "#D1FAE5"
  on-success-container: "#065F46"
  warning: "#F59E0B"
  on-warning: "#2A1700"
  warning-container: "#FEF3C7"
  on-warning-container: "#92400E"
  danger: "#DC2626"
  on-danger: "#FFFFFF"
  danger-container: "#FEE2E2"
  on-danger-container: "#991B1B"
  error: "#EF4444"
  on-error: "#410004"
```

## Typography

A technical three-family pairing keeps workstation telemetry and execution logs effortless to scan on a 390px mobile viewport: **Space Grotesk** for screen titles and metric readouts, **Geist** for UI labels and plan summaries, and **Space Mono** for live terminal logs, IP/SSID identifiers, and tabular telemetry.

```yaml
typography:
  headline-lg:
    fontFamily: "Space Grotesk"
    fontSize: 24px
    fontWeight: 600
    lineHeight: 30px
    letterSpacing: -0.25px
  headline-md:
    fontFamily: "Space Grotesk"
    fontSize: 18px
    fontWeight: 600
    lineHeight: 24px
    letterSpacing: -0.15px
  title-md:
    fontFamily: "Space Grotesk"
    fontSize: 15px
    fontWeight: 600
    lineHeight: 20px
    letterSpacing: 0px
  body-md:
    fontFamily: "Geist"
    fontSize: 14px
    fontWeight: 400
    lineHeight: 20px
    letterSpacing: 0px
  body-sm:
    fontFamily: "Geist"
    fontSize: 12px
    fontWeight: 400
    lineHeight: 16px
    letterSpacing: 0px
  label-lg:
    fontFamily: "Geist"
    fontSize: 14px
    fontWeight: 600
    lineHeight: 20px
    letterSpacing: 0.1px
  label-sm:
    fontFamily: "Geist"
    fontSize: 12px
    fontWeight: 500
    lineHeight: 16px
    letterSpacing: 0.2px
  mono-sm:
    fontFamily: "Space Mono"
    fontSize: 12px
    fontWeight: 400
    lineHeight: 17px
    letterSpacing: 0px
  metric-lg:
    fontFamily: "Space Grotesk"
    fontSize: 22px
    fontWeight: 700
    lineHeight: 28px
    letterSpacing: -0.5px
```

## Layout & Spacing

Designed mobile-first for a `390px` Android viewport using a single-column fluid grid with `16px` horizontal page padding and `12px` vertical card gaps. A compact sticky top header (`56px`) and a fixed 4-tab bottom navigation bar (`64px`) anchor every screen, leaving generous thumb-zone clearance for primary approval and power actions.

```yaml
spacing:
  gutter-xs: 4px
  gutter-sm: 8px
  gutter-md: 12px
  gutter-lg: 16px
  gutter-xl: 24px
  page-margin: 16px
  section: 20px
```

## Elevation & Depth

Depth is communicated strictly through **tonal surface steps and 1px hairline borders** (`#E2E8F0`), never heavy drop shadows or glassmorphic blurs. Elevated cards sit at `#FFFFFF` over the `#F8FAFC` off-white canvas, while nested log boxes, progress tracks, and interactive wells step to `#F1F5F9`.

## Shapes

Crisp, technical radii balance utility precision with comfortable Android touch targets: `12px` (`md`) for primary cards, `8px` (`DEFAULT`) for buttons and nested wells, `4px` (`sm`) for log containers, and `9999px` (`full`) for status pills and toggles.

```yaml
rounded:
  sm: 4px
  DEFAULT: 8px
  md: 12px
  lg: 16px
  full: 9999px
```

## Motion & Micro-interaction

Transitions are crisp and mechanical (`120ms` `ease-out`) for toggles, collapsible drawers, and button presses. Status indicators remain static unless actively representing a running pipeline stage.

```yaml
motion:
  state-change:
    duration: 120ms
    delay: 0ms
    timingFunction: ease-out
  surface-enter:
    duration: 200ms
    delay: 0ms
    timingFunction: cubic-bezier(0.2, 0, 0, 1)
```

## Voice & Content Strategy

Copy is terse, factual, and engineering-grade—sentence case for headings and labels, monospace for identifiers and logs, and explicit verb-led action buttons (`Approve & Run`, `Switch SSID`, `Safe Shutdown Now`). No marketing fluff or vague statuses.

## Components

Component implementations live as individual HTML sticker sheet files in
`components/`. Each file contains the canonical, styled HTML components with
`<!-- COMPONENT: name -->` comment markers. Read each file before use.

- **Badge** → `@components/badge.html` — `badge-numeric`, `badge-dot`
- **Button** → `@components/button.html` — `button-primary`, `button-icon`, `button-with-icon`
- **Card** → `@components/card.html` — `card-elevated`, `card-action`, `card-interactive`, `card-interactive-2`
- **Tabs** → `@components/tabs.html` — `tabs-horizontal`, `tabs-with-icon`
- **Toggle** → `@components/toggle.html` — `toggle-standard`, `toggle-label`, `toggle-description`
