# Product Requirements Document (PRD): PrakosoDrive

## 1. Product Overview
**PrakosoDrive** (formerly *K31 HomeDrive*) is a modern, friendly, family-oriented personal cloud storage web application and Progressive Web App (PWA) inspired by Google Drive. It combines a clean glassmorphic aesthetic, dual Light/Dark mode support, and multi-device storage node management to give families a unified, intuitive place to store, preview, share, and migrate files across local and cold-storage devices.

---

## 2. Target Audience & User Roles
- **Primary Users:** Families and household members managing shared photos, videos, documents, and backups.
- **Role-Based Access (Shared Family):**
  - **Owner:** Full control over files, folders, storage nodes, and family access permissions.
  - **Editor:** Can upload, rename, organize, and share files.
  - **Viewer:** Read-only access to view, preview, and download shared files.

---

## 3. Design System & Visual Direction
- **Design System:** `K31 HomeDrive` (adapted to **PrakosoDrive** branding)
- **Color Palette:** Primary `#2563eb` (Blue), paired with semantic surface tokens (`#f8f9ff` light surface, `#eff4ff` container low) and full **Dark Mode** equivalents.
- **Typography:** `Plus Jakarta Sans` across headlines, labels, and body text.
- **Shape & Elevation:** `8px` (`ROUND_EIGHT`) border radius, frosted-glass (`backdrop-blur`) surfaces, subtle borders, and soft elevation.
- **Background:** Subtle, non-interactive (`pointer-events-none`, `z-0`) seamless doodle pattern (clouds, folders, stars, paper planes, sparkles) at ~2.5%–3% opacity, locked behind foreground content (`z-10+`).
- **Brand Identity:** Custom PrakosoDrive cloud logo (`IMAGE_14`) positioned alongside the **PrakosoDrive** wordmark.

---

## 4. Core Features & Functional Requirements

### 4.1 Navigation & Layout
- **Desktop:**
  - **TopNavBar:** Search bar on the left, view toggle (`grid_view` / list), theme toggle (`contrast` for Light/Dark Mode), and user profile avatar (triggers Login/Account modal).
  - **SideNavBar:** Primary `+ Upload / New` CTA, 5 navigation tabs (**My Drive**, **Shared Family**, **Photos & Videos**, **Recent**, **Trash**), storage quota indicator (`42.5 GB of 150 GB used · SSD Fallback`), and **Storage Nodes** section.
- **Mobile (PWA):**
  - Compact top header with PrakosoDrive logo, search, view toggle (Grid/List), and Account/Avatar button.
  - Pull-down / swipe-to-refresh gesture indicator.
  - Floating `+ Upload` / `+ New` action button opening an interactive **Upload Bottom Sheet**.
  - Frosted-glass 4-tab bottom navigation (**My Drive / Files**, **Shared**, **Photos**, **Recent**) plus **Trash** management access.

### 4.2 File & Folder Management
- **View Modes:** Toggle between 2-column/multi-column **Grid View** and **List View** on both desktop and mobile.
- **Sorting:** Sort files and folders by **Name**, **Date**, or **Size**.
- **3-Dot Context Menu Actions:**
  - Preview, Download, Share to Family, Rename, **Migrate to Device...**, and Delete (move to Trash).
- **Trash Management:** Dedicated Trash view with restore and permanent delete capabilities.

### 4.3 File Preview (Photo & PDF)
- Interactive modal/screen previewing images and PDFs with file metadata (size, date, owner) and quick actions: **Download**, **Share to Family**, and **Delete**.

### 4.4 Upload & Chunked Transfer
- **Upload Bottom Sheet (Mobile) / Upload Modal (Desktop):** Quick options to upload files, photos/videos, or create new folders.
- **Upload Progress Tray:** Persistent bottom-right tray on desktop showing active chunked uploads (e.g., `IMG_4021.mp4 — 68% · 4.2 MB/s`).

### 4.5 Storage Nodes & Device Migration
- **Storage Nodes Panel:** Located in the desktop sidebar and mobile **Files** tab, displaying connected devices with live status pills and free space:
  - `ASUS K31AM-J · Primary` (`Online` · `107.5 GB free`)
  - `Laptop-i5 · Cold Storage` (`Offline` · `412.0 GB free`)
- **Migrate to Device Modal:** Glassmorphic modal triggered from any file/folder 3-dot menu allowing users to **Move** or **Copy** items between storage nodes with live **SHA-256 verification & migration progress**.

### 4.6 Authentication
- **Login / Account Modal:** Accessible from the top-right Avatar button for switching family accounts or signing in.

---

## 5. Screen Inventory
- **Desktop:**
  - `PrakosoDrive - Interactive Function Explorer`
  - `PrakosoDrive - File Preview (Foto/PDF)`
  - `K31 HomeDrive - Light Mode` & `Dark Mode`
- **Mobile:**
  - `PrakosoDrive - Interactive Mobile Explorer` (Light & Dark Mode)
  - `PrakosoDrive - Mobile My Drive & Upload Sheet` (Light & Dark Mode)
  - `PrakosoDrive - Mobile Login & File Preview` (Light & Dark Mode)
  - `PrakosoDrive - Mobile Shared Family (Dark Mode)`
  - `PrakosoDrive - Mobile View`
