import React, { useEffect, useRef, useState } from 'react';
import type { HubApiClient } from '../api';
import type {
  DeviceItem,
  JobItem,
  OutboxArtifact,
  SwitchboardAccount,
  TranscriptEntry,
} from '../types';

interface AgentQueueViewProps {
  api: HubApiClient;
  devices: DeviceItem[];
  jobs: JobItem[];
  selectedJob: JobItem | null;
  onSelectJob: (job: JobItem) => void;
  uxAutoEnabled: boolean;
  uxProvider: 'stitch' | 'ux_pilot';
  autoApprove: boolean;
  accounts: SwitchboardAccount[];
  onToggleUxAuto: (next: boolean) => void;
  onChangeUxProvider: (prov: 'stitch' | 'ux_pilot') => void;
  onToggleAutoApprove: (next: boolean) => void;
  onSelectAccount: (accId: string) => void;
  onRefreshAll: () => Promise<void>;
  focusPlanOnly?: boolean;
}

const PIPELINE_STAGES: Array<{ key: string; label: string }> = [
  { key: 'UNPACKING', label: 'Unpack' },
  { key: 'UX_DESIGNING', label: 'UX' },
  { key: 'WAITING_PLAN_APPROVAL', label: 'Plan' },
  { key: 'CODING', label: 'Code' },
  { key: 'PACKING', label: 'Pack' },
];

function stageRank(state: JobItem['state']): number {
  switch (state) {
    case 'QUEUED':
      return 0;
    case 'UNPACKING':
      return 1;
    case 'UX_DESIGNING':
      return 2;
    case 'WAITING_PLAN_APPROVAL':
      return 3;
    case 'CODING':
    case 'TESTING':
      return 4;
    case 'PACKING':
      return 5;
    case 'READY_FOR_PULL':
    case 'DONE':
      return 6;
    default:
      return 0;
  }
}

export const AgentQueueView: React.FC<AgentQueueViewProps> = ({
  api,
  devices,
  jobs,
  selectedJob,
  onSelectJob,
  uxAutoEnabled,
  uxProvider,
  autoApprove,
  accounts,
  onToggleUxAuto,
  onChangeUxProvider,
  onToggleAutoApprove,
  onSelectAccount,
  onRefreshAll,
  focusPlanOnly = false,
}) => {
  const agentNodes = devices.filter((d) => d.role === 'HUB_AGENT' || d.role === 'LAPTOP_AGENT');
  const [targetDeviceId, setTargetDeviceId] = useState<string>(
    agentNodes[0]?.device_id || 'hub-k31am-primary'
  );
  const [planMarkdown, setPlanMarkdown] = useState<string>('');
  const [transcript, setTranscript] = useState<TranscriptEntry[]>([]);
  const [outboxOpen, setOutboxOpen] = useState(false);
  const [outboxList, setOutboxList] = useState<OutboxArtifact[]>([]);
  const [sendModalOpen, setSendModalOpen] = useState(false);

  // Form state for "+ Send Project" (2 Mode Tabs: New Project & Handoff)
  const [sendTab, setSendTab] = useState<'new' | 'handoff'>('new');
  const [newProjectName, setNewProjectName] = useState('pulse-cli-sync');
  const [newStack, setNewStack] = useState<'auto' | 'nodejs' | 'python' | 'flutter'>('auto');
  const [newPm, setNewPm] = useState<'auto' | 'npm' | 'pnpm' | 'pip' | 'uv' | 'dart' | 'flutter'>('auto');
  const [newPrompt, setNewPrompt] = useState(
    'Implement SHA-256 manifest verification and atomic delta sync.'
  );
  const [handoffZipFile, setHandoffZipFile] = useState<File | null>(null);
  const [handoffShaFile, setHandoffShaFile] = useState<File | null>(null);
  const [handoffResumePrompt, setHandoffResumePrompt] = useState('');
  const [copiedHandoffCmd, setCopiedHandoffCmd] = useState(false);

  // State untuk Cancel Queue / Abort Job & Hapus
  const [cancelConfirmOpen, setCancelConfirmOpen] = useState(false);
  const [cancelReason, setCancelReason] = useState('');

  const [revisionNote, setRevisionNote] = useState('');
  const [showRevisionInput, setShowRevisionInput] = useState(false);
  const [actionBusy, setActionBusy] = useState(false);
  const [feedbackBanner, setFeedbackBanner] = useState('');

  const logContainerRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    if (agentNodes.length > 0 && !agentNodes.some((n) => n.device_id === targetDeviceId)) {
      setTargetDeviceId(agentNodes[0].device_id);
    }
  }, [agentNodes, targetDeviceId]);

  useEffect(() => {
    if (!selectedJob) {
      setPlanMarkdown('');
      setTranscript([]);
      return;
    }
    let active = true;
    const loadDetails = async () => {
      try {
        const [planRes, trRes] = await Promise.all([
          api.getJobPlan(selectedJob.job_id),
          api.getJobTranscript(selectedJob.job_id),
        ]);
        if (!active) return;
        setPlanMarkdown(planRes.markdown);
        setTranscript(trRes.entries);
      } catch {
        // ignore transient errors
      }
    };
    void loadDetails();
    return () => {
      active = false;
    };
  }, [api, selectedJob?.job_id, selectedJob?.state, selectedJob?.updated_at]);

  useEffect(() => {
    if (logContainerRef.current) {
      logContainerRef.current.scrollTop = logContainerRef.current.scrollHeight;
    }
  }, [transcript]);

  const handleStackChange = (st: 'auto' | 'nodejs' | 'python' | 'flutter') => {
    setNewStack(st);
    if (st === 'auto') setNewPm('auto');
    else if (st === 'nodejs') setNewPm('pnpm');
    else if (st === 'python') setNewPm('uv');
    else setNewPm('flutter');
  };

  const handleOpenOutbox = async () => {
    setOutboxOpen(true);
    try {
      const res = await api.listOutbox();
      setOutboxList(res.outbox);
    } catch {
      setOutboxList([]);
    }
  };

  const handleSendProject = async (ev: React.FormEvent) => {
    ev.preventDefault();
    setActionBusy(true);
    setFeedbackBanner('');
    try {
      if (sendTab === 'handoff') {
        if (!handoffZipFile) {
          throw new Error('Pilih file arsip .agpack.zip proyek terlebih dahulu.');
        }
        const fd = new FormData();
        fd.append('archive', handoffZipFile);
        if (handoffShaFile) fd.append('sha256_file', handoffShaFile);
        fd.append('target_device_id', targetDeviceId);
        fd.append('resume_prompt', handoffResumePrompt.trim());
        fd.append('ux_enabled', String(uxAutoEnabled));
        fd.append('ux_provider', uxProvider);
        fd.append('auto_approve', String(autoApprove));

        const created = await api.createHandoffJob(fd);
        setSendModalOpen(false);
        setHandoffZipFile(null);
        setHandoffShaFile(null);
        setHandoffResumePrompt('');
        await onRefreshAll();
        onSelectJob(created);
        return;
      }

      const created = await api.createJob({
        project_name: newProjectName.trim(),
        target_device_id: targetDeviceId,
        stack: newStack,
        package_manager: newPm,
        prompt: newPrompt.trim(),
        ux_enabled: uxAutoEnabled,
        ux_provider: uxProvider,
        auto_approve: autoApprove,
      });
      setSendModalOpen(false);
      await onRefreshAll();
      onSelectJob(created);
    } catch (err) {
      setFeedbackBanner(err instanceof Error ? err.message : 'Gagal mengirim job.');
    } finally {
      setActionBusy(false);
    }
  };

  const handleConfirmCancelJob = async () => {
    if (!selectedJob) return;
    setActionBusy(true);
    setFeedbackBanner('');
    try {
      await api.cancelJob(
        selectedJob.job_id,
        cancelReason.trim() || 'Cancelled by operator from Head Control UI'
      );
      setCancelConfirmOpen(false);
      setCancelReason('');
      await onRefreshAll();
    } catch (err) {
      setFeedbackBanner(err instanceof Error ? err.message : 'Gagal membatalkan job.');
    } finally {
      setActionBusy(false);
    }
  };

  const handleDeleteTerminalJob = async () => {
    if (!selectedJob) return;
    setActionBusy(true);
    setFeedbackBanner('');
    try {
      await api.deleteJob(selectedJob.job_id);
      await onRefreshAll();
    } catch (err) {
      setFeedbackBanner(err instanceof Error ? err.message : 'Gagal menghapus job dari daftar.');
    } finally {
      setActionBusy(false);
    }
  };

  const handoffOneClickCmd = `.\\win11-client\\send_to_k31.ps1 -ProjectDir "<path>" -Mode handoff -TargetDevice ${targetDeviceId}`;
  const isCancellable =
    selectedJob !== null &&
    [
      'QUEUED',
      'UNPACKING',
      'UX_DESIGNING',
      'WAITING_PLAN_APPROVAL',
      'CODING',
      'TESTING',
      'PACKING',
      'SESSION_EXPIRED',
    ].includes(selectedJob.state);
  const isDeletable =
    selectedJob !== null &&
    ['CANCELLED', 'DONE', 'FAILED_INTEGRITY_HALT'].includes(selectedJob.state);

  const handlePlanDecision = async (approved: boolean, action: 'approve' | 'revise_ux') => {
    if (!selectedJob) return;
    setActionBusy(true);
    setFeedbackBanner('');
    try {
      await api.approveOrRevisePlan(selectedJob.job_id, approved, action, revisionNote);
      setShowRevisionInput(false);
      setRevisionNote('');
      await onRefreshAll();
    } catch (err) {
      setFeedbackBanner(err instanceof Error ? err.message : 'Gagal memproses keputusan plan.');
    } finally {
      setActionBusy(false);
    }
  };

  const handleAckPull = async (item: OutboxArtifact) => {
    if (!item.sha256) return;
    setActionBusy(true);
    try {
      await api.acknowledgeOutboxPull(item.job_id, item.sha256);
      const refreshed = await api.listOutbox();
      setOutboxList(refreshed.outbox);
      await onRefreshAll();
    } catch (err) {
      setFeedbackBanner(err instanceof Error ? err.message : 'Gagal konfirmasi pull SHA-256.');
    } finally {
      setActionBusy(false);
    }
  };

  const activeAccount = accounts.find((a) => a.active) || accounts[0];
  const currentRank = selectedJob ? stageRank(selectedJob.state) : 0;
  const shaPreview = (
    selectedJob?.outbox_sha256 ||
    selectedJob?.inbox_sha256 ||
    '9f3c2a'
  ).slice(0, 6);

  return (
    <div className="flex flex-col gap-gutter-lg">
      {/* Top Bar: Target Agent Device Selector + Primary/Secondary Actions */}
      <header className="flex flex-wrap items-center justify-between gap-gutter-md pb-gutter-lg border-b border-border-subtle">
        <div className="flex flex-wrap items-center gap-gutter-md">
          <div className="flex flex-col gap-gutter-xs">
            <h1 className="font-headline text-headline-lg text-on-surface">
              {focusPlanOnly ? 'Implementation Plan Gate' : 'Agent Queue'}
            </h1>
            <div className="flex flex-wrap items-center gap-gutter-sm">
              <div className="relative inline-flex items-center">
                <span
                  className="material-symbols-outlined text-body-md text-on-healthy-container absolute left-gutter-sm pointer-events-none"
                  aria-hidden="true"
                >
                  dns
                </span>
                <select
                  aria-label="Target Agent Device"
                  value={targetDeviceId}
                  onChange={(e) => setTargetDeviceId(e.target.value)}
                  className="bg-surface-elevated border border-border-subtle rounded pl-8 pr-6 py-gutter-xs font-mono text-mono-sm text-on-surface focus:outline-none focus:ring-2 focus:ring-primary cursor-pointer"
                >
                  {agentNodes.map((d) => (
                    <option key={d.device_id} value={d.device_id}>
                      {d.name} ({d.worker_state})
                    </option>
                  ))}
                </select>
              </div>

              {jobs.length > 0 && (
                <select
                  aria-label="Select Active Job"
                  value={selectedJob?.job_id || ''}
                  onChange={(e) => {
                    const found = jobs.find((j) => j.job_id === e.target.value);
                    if (found) onSelectJob(found);
                  }}
                  className="bg-surface-elevated border border-border-subtle rounded px-gutter-sm py-gutter-xs font-mono text-mono-sm text-on-surface focus:outline-none focus:ring-2 focus:ring-primary"
                >
                  {jobs.map((j) => (
                    <option key={j.job_id} value={j.job_id}>
                      {j.project_name} · {j.state}
                    </option>
                  ))}
                </select>
              )}

              <span className="font-mono text-mono-sm text-on-surface-muted hidden sm:inline">
                /srv/ag/workspaces
              </span>
            </div>
          </div>
        </div>

        <div className="flex flex-wrap items-center gap-gutter-sm">
          <span
            role="status"
            className="inline-flex items-center gap-gutter-xs px-gutter-md py-gutter-xs rounded-full bg-healthy-container border border-border-subtle text-on-healthy-container"
          >
            <span className="material-symbols-outlined text-label-md" aria-hidden="true">
              verified_user
            </span>
            <span className="font-mono text-mono-sm tabular-nums">
              SHA-256 Verified · {shaPreview}
            </span>
          </span>

          <button
            type="button"
            onClick={handleOpenOutbox}
            className="inline-flex items-center justify-center gap-gutter-sm px-gutter-md py-gutter-sm rounded bg-surface-elevated border border-border-subtle text-on-surface font-label text-label-lg transition-colors duration-state-change hover:bg-surface-hover hover:border-border-strong"
          >
            <span className="material-symbols-outlined text-title-md text-on-surface-subtle">
              download
            </span>
            <span>Pull &amp; Re-Scaffold</span>
          </button>

          <button
            type="button"
            onClick={() => setSendModalOpen(true)}
            className="inline-flex items-center justify-center gap-gutter-sm px-gutter-lg py-gutter-sm rounded bg-primary text-on-primary font-label text-label-lg transition-colors duration-state-change hover:opacity-90"
          >
            <span className="material-symbols-outlined text-title-md">add</span>
            <span>Send Project</span>
          </button>

          {isCancellable && (
            <button
              type="button"
              disabled={actionBusy}
              onClick={() => setCancelConfirmOpen(true)}
              className="inline-flex items-center justify-center gap-gutter-xs px-gutter-md py-gutter-sm rounded bg-halt-container border border-halt text-on-halt-container font-label text-label-md hover:opacity-90 disabled:opacity-50"
            >
              <span className="material-symbols-outlined text-title-md">cancel</span>
              <span>{selectedJob?.state === 'QUEUED' ? 'Cancel Queue' : 'Abort Job'}</span>
            </button>
          )}

          {isDeletable && (
            <button
              type="button"
              disabled={actionBusy}
              onClick={() => void handleDeleteTerminalJob()}
              className="inline-flex items-center justify-center gap-gutter-xs px-gutter-md py-gutter-sm rounded bg-surface-elevated border border-border-strong text-on-surface-muted font-label text-label-md hover:text-on-halt-container disabled:opacity-50"
            >
              <span className="material-symbols-outlined text-title-md">delete</span>
              <span>Hapus dari Daftar</span>
            </button>
          )}
        </div>
      </header>

      {feedbackBanner && (
        <div className="p-gutter-sm rounded bg-halt-container border border-halt text-on-halt-container font-body text-body-sm">
          {feedbackBanner}
        </div>
      )}

      {/* Mobile Compact Pipeline Stepper Card (Stitch Mobile Ergonomics) */}
      {selectedJob && (
        <article className="lg:hidden bg-surface-elevated border border-border-subtle rounded-md p-gutter-md flex flex-col gap-gutter-md">
          <header className="flex items-start justify-between gap-gutter-sm">
            <div className="flex flex-col min-w-0">
              <span className="font-label text-label-sm text-on-surface-muted">Active Job</span>
              <h2 className="font-headline text-headline-md text-on-surface truncate">
                {selectedJob.project_name}
              </h2>
            </div>
            <span className="shrink-0 inline-flex items-center gap-1 px-2.5 py-1 rounded-full bg-primary-container text-on-primary-container font-label text-label-sm">
              <span className="material-symbols-outlined text-body-sm">laptop_chromebook</span>
              <span>{selectedJob.target_device_id || 'Hub'}</span>
            </span>
          </header>

          <div className="grid grid-cols-5 gap-1.5 items-center" aria-label="Pipeline stages">
            {PIPELINE_STAGES.map((stage, idx) => {
              const stepNum = idx + 1;
              const isDone = currentRank > stepNum;
              const isCurrent = currentRank === stepNum;
              return (
                <div key={stage.key} className="flex flex-col items-center gap-1">
                  <div
                    className={`w-full h-1.5 rounded-full ${
                      isDone
                        ? 'bg-healthy'
                        : isCurrent
                        ? 'bg-primary'
                        : 'bg-surface-hover border border-border-subtle'
                    }`}
                  />
                  <span
                    className={`font-label text-label-sm ${
                      isCurrent ? 'text-primary' : isDone ? 'text-on-surface' : 'text-on-surface-muted'
                    }`}
                  >
                    {stage.label}
                  </span>
                </div>
              );
            })}
          </div>
        </article>
      )}

      {/* Job Configuration & Multi-Account Switchboard Card */}
      {!focusPlanOnly && (
        <section className="bg-surface-elevated border border-border-subtle rounded-md p-gutter-lg flex flex-col gap-gutter-lg">
          <div className="flex flex-wrap items-center justify-between gap-gutter-md border-b border-border-subtle pb-gutter-md">
            <div>
              <h2 className="font-headline text-headline-md text-on-surface-elevated">
                Job Configuration
              </h2>
              <p className="font-body text-body-sm text-on-surface-muted">
                Autonomous UX generation, approval gate policy, and multi-account quota switchboard
              </p>
            </div>
            <span className="font-mono text-mono-sm text-on-surface-muted tabular-nums">
              job_id: {selectedJob?.job_id || 'ready_to_dispatch'}
              {selectedJob?.job_type === 'handoff' ? ' · HANDOFF' : ''}
            </span>
          </div>

          <div className="grid grid-cols-1 xl:grid-cols-12 gap-gutter-lg items-start">
            {/* Toggles & UX Provider Selector */}
            <div className="xl:col-span-6 flex flex-col gap-gutter-md">
              <div className="flex flex-wrap items-center justify-between gap-gutter-md p-gutter-md rounded bg-surface-subtle border border-border-subtle">
                <div className="flex items-center gap-gutter-md">
                  <button
                    type="button"
                    role="switch"
                    aria-checked={uxAutoEnabled}
                    aria-label="Enable Full-Auto UX Designing"
                    onClick={() => onToggleUxAuto(!uxAutoEnabled)}
                    className={`relative inline-flex h-5 w-9 shrink-0 cursor-pointer items-center rounded-full p-0.5 transition-colors duration-state-change ${
                      uxAutoEnabled ? 'bg-primary' : 'bg-surface-hover border border-border-strong'
                    }`}
                  >
                    <span
                      className={`pointer-events-none block h-3.5 w-3.5 rounded-full transition-transform duration-state-change ${
                        uxAutoEnabled
                          ? 'bg-on-primary translate-x-4'
                          : 'bg-on-surface-muted translate-x-0'
                      }`}
                    />
                  </button>
                  <div className="flex flex-col">
                    <span className="font-label text-label-lg text-on-surface">
                      Enable Full-Auto UX Designing
                    </span>
                    <span className="font-body text-body-sm text-on-surface-muted">
                      Generate screen mockups prior to codegen
                    </span>
                  </div>
                </div>

                <div
                  role="group"
                  aria-label="UX Design Provider"
                  className="inline-flex rounded bg-surface border border-border-subtle p-0.5"
                >
                  <button
                    type="button"
                    aria-pressed={uxProvider === 'stitch'}
                    onClick={() => onChangeUxProvider('stitch')}
                    className={`px-gutter-md py-gutter-xs rounded-sm font-label text-label-md transition-colors duration-state-change ${
                      uxProvider === 'stitch'
                        ? 'bg-primary-container text-on-primary-container'
                        : 'text-on-surface-muted hover:text-on-surface'
                    }`}
                  >
                    Google Stitch
                  </button>
                  <button
                    type="button"
                    aria-pressed={uxProvider === 'ux_pilot'}
                    onClick={() => onChangeUxProvider('ux_pilot')}
                    className={`px-gutter-md py-gutter-xs rounded-sm font-label text-label-md transition-colors duration-state-change ${
                      uxProvider === 'ux_pilot'
                        ? 'bg-primary-container text-on-primary-container'
                        : 'text-on-surface-muted hover:text-on-surface'
                    }`}
                  >
                    UX Pilot
                  </button>
                </div>
              </div>

              <div className="flex items-center justify-between gap-gutter-md p-gutter-md rounded bg-surface-subtle border border-border-subtle">
                <div className="flex items-center gap-gutter-md">
                  <button
                    type="button"
                    role="switch"
                    aria-checked={autoApprove}
                    aria-label="Auto-Approve Implementation Plan"
                    onClick={() => onToggleAutoApprove(!autoApprove)}
                    className={`relative inline-flex h-5 w-9 shrink-0 cursor-pointer items-center rounded-full p-0.5 transition-colors duration-state-change ${
                      autoApprove ? 'bg-primary' : 'bg-surface-hover border border-border-strong'
                    }`}
                  >
                    <span
                      className={`pointer-events-none block h-3.5 w-3.5 rounded-full transition-transform duration-state-change ${
                        autoApprove
                          ? 'bg-on-primary translate-x-4'
                          : 'bg-on-surface-muted translate-x-0'
                      }`}
                    />
                  </button>
                  <div className="flex flex-col">
                    <span className="font-label text-label-lg text-on-surface">
                      Auto-Approve Implementation Plan
                    </span>
                    <span className="font-body text-body-sm text-on-surface-muted">
                      Skip manual sign-off gate after UX &amp; planning
                    </span>
                  </div>
                </div>
                <span className="shrink-0 font-label text-label-sm text-on-surface-muted px-gutter-sm py-0.5 rounded bg-surface border border-border-subtle">
                  {autoApprove ? 'Auto Gate' : 'Manual Gate'}
                </span>
              </div>
            </div>

            {/* Multi-Account Switchboard Quota Pills */}
            <div className="xl:col-span-6 flex flex-col gap-gutter-sm p-gutter-md rounded bg-surface-subtle border border-border-subtle">
              <div className="flex items-center justify-between gap-gutter-sm">
                <span className="font-label text-label-lg text-on-surface">
                  Multi-Account Switchboard
                </span>
                <span className="font-mono text-mono-sm text-on-surface-muted tabular-nums">
                  Active: {activeAccount?.id || 'Account 1'}
                </span>
              </div>
              <div className="grid grid-cols-1 sm:grid-cols-3 gap-gutter-sm">
                {accounts.map((acc) => {
                  const low = acc.quota_pct <= 25;
                  return (
                    <button
                      key={acc.id}
                      type="button"
                      onClick={() => onSelectAccount(acc.id)}
                      className={`flex flex-col gap-gutter-xs p-gutter-sm rounded border text-left transition-colors duration-state-change ${
                        acc.active
                          ? 'bg-primary-container border-primary'
                          : 'bg-surface-elevated border-border-subtle hover:bg-surface-hover'
                      }`}
                    >
                      <div className="flex items-center justify-between gap-gutter-xs">
                        <span className="font-label text-label-md text-on-surface truncate">
                          {acc.id}
                        </span>
                        <span
                          className={`font-mono text-mono-sm tabular-nums ${
                            low ? 'text-on-warning-container' : 'text-on-healthy-container'
                          }`}
                        >
                          {acc.quota_pct}%
                        </span>
                      </div>
                      <div className="w-full h-1.5 rounded-full bg-surface overflow-hidden">
                        <div
                          className={`h-full rounded-full ${low ? 'bg-warning' : 'bg-healthy'}`}
                          style={{ width: `${Math.max(4, Math.min(100, acc.quota_pct))}%` }}
                        />
                      </div>
                    </button>
                  );
                })}
              </div>
            </div>
          </div>
        </section>
      )}

      {/* Primary Workspace Split: Implementation Plan Approval + Live Execution Log */}
      <div className="grid grid-cols-1 xl:grid-cols-12 gap-gutter-lg items-stretch">
        {/* Implementation Plan Approval Panel */}
        <article
          className={`${
            focusPlanOnly ? 'xl:col-span-12' : 'xl:col-span-6'
          } bg-surface-elevated border border-border-subtle rounded-md p-gutter-lg flex flex-col justify-between gap-gutter-md`}
        >
          <div className="flex flex-col gap-gutter-md">
            <header className="flex flex-wrap items-center justify-between gap-gutter-sm border-b border-border-subtle pb-gutter-md">
              <div className="flex items-center gap-gutter-sm">
                <span className="material-symbols-outlined text-title-md text-primary">
                  description
                </span>
                <h2 className="font-mono text-mono-md text-on-surface-elevated">
                  implementation_plan.md
                </h2>
              </div>

              {selectedJob?.state === 'WAITING_PLAN_APPROVAL' ? (
                <span className="inline-flex items-center gap-gutter-xs px-gutter-sm py-0.5 rounded-full bg-warning-container text-on-warning-container font-label text-label-sm">
                  <span className="w-1.5 h-1.5 rounded-full bg-warning" />
                  <span>Awaiting Approval</span>
                </span>
              ) : selectedJob?.plan_approved_at ? (
                <span className="inline-flex items-center gap-gutter-xs px-gutter-sm py-0.5 rounded-full bg-healthy-container text-on-healthy-container font-label text-label-sm">
                  <span className="w-1.5 h-1.5 rounded-full bg-healthy" />
                  <span>Approved</span>
                </span>
              ) : (
                <span className="inline-flex items-center gap-gutter-xs px-gutter-sm py-0.5 rounded-full bg-surface-hover border border-border-subtle text-on-surface-muted font-mono text-mono-sm">
                  <span>{selectedJob?.state || 'NO_ACTIVE_JOB'}</span>
                </span>
              )}
            </header>

            <div className="bg-surface-terminal border border-border-subtle rounded p-gutter-lg font-mono text-mono-sm text-on-surface-terminal whitespace-pre-wrap max-h-80 overflow-y-auto">
              {selectedJob
                ? planMarkdown || 'Waiting for agent worker to generate implementation_plan.md...'
                : 'No job selected. Click "+ Send Project" to dispatch a new workspace package to ASUS K31AM-J or a Laptop Agent.'}
            </div>

            {showRevisionInput && (
              <div className="flex flex-col gap-gutter-xs">
                <input
                  type="text"
                  value={revisionNote}
                  onChange={(e) => setRevisionNote(e.target.value)}
                  placeholder="Catatan revisi UX / arsitektur untuk Agent..."
                  className="px-gutter-md py-gutter-sm rounded bg-surface-terminal border border-border-subtle font-body text-body-sm text-on-surface"
                />
              </div>
            )}
          </div>

          <footer className="flex flex-wrap items-center justify-between gap-gutter-sm pt-gutter-md border-t border-border-subtle">
            <span className="font-mono text-mono-sm text-on-surface-muted tabular-nums">
              {selectedJob
                ? `${selectedJob.stack}/${selectedJob.package_manager} · ${selectedJob.project_name}`
                : '0 pending gates'}
            </span>
            <div className="flex flex-wrap items-center gap-gutter-sm w-full sm:w-auto">
              <button
                type="button"
                disabled={!selectedJob || selectedJob.state !== 'WAITING_PLAN_APPROVAL' || actionBusy}
                onClick={() => {
                  if (!showRevisionInput) {
                    setShowRevisionInput(true);
                  } else {
                    void handlePlanDecision(false, 'revise_ux');
                  }
                }}
                className="flex-1 sm:flex-initial inline-flex items-center justify-center gap-gutter-xs px-gutter-md py-gutter-sm rounded bg-surface-elevated border border-border-subtle text-on-surface font-label text-label-lg hover:bg-surface-hover disabled:opacity-40"
              >
                <span className="material-symbols-outlined text-title-md text-on-surface-subtle">
                  edit_note
                </span>
                <span>{showRevisionInput ? 'Send Revision' : 'Request Revision'}</span>
              </button>

              <button
                type="button"
                disabled={!selectedJob || selectedJob.state !== 'WAITING_PLAN_APPROVAL' || actionBusy}
                onClick={() => void handlePlanDecision(true, 'approve')}
                className="flex-1 sm:flex-initial inline-flex items-center justify-center gap-gutter-xs px-gutter-lg py-gutter-sm rounded bg-healthy text-on-healthy font-label text-label-lg hover:opacity-90 disabled:opacity-40"
              >
                <span className="material-symbols-outlined text-title-md">check_circle</span>
                <span>Approve &amp; Execute</span>
              </button>
            </div>
          </footer>
        </article>

        {/* Live Execution Log Terminal (`transcript.jsonl`) */}
        {!focusPlanOnly && (
          <section className="xl:col-span-6 bg-surface-elevated border border-border-subtle rounded-md p-gutter-lg flex flex-col gap-gutter-md">
            <header className="flex flex-wrap items-center justify-between gap-gutter-sm border-b border-border-subtle pb-gutter-md">
              <div className="flex items-center gap-gutter-sm">
                <span className="material-symbols-outlined text-title-md text-on-surface-subtle">
                  terminal
                </span>
                <h2 className="font-mono text-mono-md text-on-surface-elevated">transcript.jsonl</h2>
              </div>
              <span className="inline-flex items-center gap-gutter-xs px-gutter-sm py-0.5 rounded-full bg-primary-container text-on-primary-container font-mono text-mono-sm">
                <span className="w-1.5 h-1.5 rounded-full bg-primary" />
                <span>{selectedJob?.state || 'IDLE'}</span>
              </span>
            </header>

            <div
              ref={logContainerRef}
              role="log"
              aria-live="polite"
              className="flex-1 bg-surface-terminal border border-border-subtle rounded p-gutter-md font-mono text-mono-sm text-on-surface-terminal flex flex-col gap-gutter-xs overflow-y-auto min-h-64 max-h-80"
            >
              {transcript.length === 0 ? (
                <div className="text-on-surface-muted">
                  [READY] Stream connected. Waiting for job events on /api/jobs/events...
                </div>
              ) : (
                transcript.map((row) => {
                  const timeShort = row.timestamp
                    ? row.timestamp.slice(11, 19)
                    : '00:00:00';
                  const isWarn = row.level === 'WARN' || row.state === 'WAITING_PLAN_APPROVAL';
                  const isErr = row.level === 'ERROR' || row.state === 'FAILED_INTEGRITY_HALT';
                  return (
                    <div key={`${row.log_id}-${row.timestamp}`} className="flex gap-gutter-sm">
                      <span className="text-on-surface-muted shrink-0 tabular-nums">
                        {timeShort}
                      </span>
                      <span
                        className={`shrink-0 ${
                          isErr
                            ? 'text-on-halt-container'
                            : isWarn
                            ? 'text-on-warning-container'
                            : 'text-on-healthy-container'
                        }`}
                      >
                        [{row.state}]
                      </span>
                      <span className="break-words">{row.message}</span>
                    </div>
                  );
                })
              )}
            </div>

            <footer className="flex items-center justify-between gap-gutter-sm pt-gutter-xs">
              <span className="font-mono text-mono-sm text-on-surface-muted tabular-nums">
                stream: tail -f transcript.jsonl
              </span>
              <span className="font-mono text-mono-sm text-on-surface-muted tabular-nums">
                SSE + WebSocket Live
              </span>
            </footer>
          </section>
        )}
      </div>

      {/* Modal: + Send Project (2 Tab: New Project & Continue / Handoff Project) */}
      {sendModalOpen && (
        <div className="fixed inset-0 z-40 bg-surface/90 flex items-center justify-center p-gutter-lg overflow-y-auto">
          <form
            onSubmit={handleSendProject}
            className="w-full max-w-xl bg-surface-elevated border border-border-strong rounded-lg p-gutter-xl flex flex-col gap-gutter-md"
          >
            <header className="flex items-center justify-between border-b border-border-subtle pb-gutter-sm">
              <h2 className="font-headline text-headline-md text-on-surface">
                + Send Project to Fleet Node
              </h2>
              <button
                type="button"
                onClick={() => setSendModalOpen(false)}
                className="text-on-surface-muted hover:text-on-surface"
              >
                <span className="material-symbols-outlined">close</span>
              </button>
            </header>

            {/* 2 Mode Tabs */}
            <div className="inline-flex self-start rounded bg-surface border border-border-subtle p-0.5">
              <button
                type="button"
                onClick={() => setSendTab('new')}
                className={`px-gutter-md py-gutter-xs rounded-sm font-label text-label-md ${
                  sendTab === 'new'
                    ? 'bg-primary-container text-on-primary-container'
                    : 'text-on-surface-muted hover:text-on-surface'
                }`}
              >
                New Project
              </button>
              <button
                type="button"
                onClick={() => setSendTab('handoff')}
                className={`px-gutter-md py-gutter-xs rounded-sm font-label text-label-md ${
                  sendTab === 'handoff'
                    ? 'bg-primary-container text-on-primary-container'
                    : 'text-on-surface-muted hover:text-on-surface'
                }`}
              >
                Continue / Handoff Project (Setengah Jalan)
              </button>
            </div>

            <label className="flex flex-col gap-gutter-xs">
              <span className="font-label text-label-md text-on-surface">Target Agent Device</span>
              <select
                value={targetDeviceId}
                onChange={(e) => setTargetDeviceId(e.target.value)}
                className="px-gutter-md py-gutter-sm rounded bg-surface-terminal border border-border-subtle font-mono text-mono-sm text-on-surface"
              >
                {agentNodes.map((d) => (
                  <option key={d.device_id} value={d.device_id}>
                    {d.name} ({d.role} · {d.worker_state})
                  </option>
                ))}
              </select>
            </label>

            {sendTab === 'new' ? (
              <>
                <label className="flex flex-col gap-gutter-xs">
                  <span className="font-label text-label-md text-on-surface">Project Name</span>
                  <input
                    type="text"
                    required
                    value={newProjectName}
                    onChange={(e) => setNewProjectName(e.target.value)}
                    className="px-gutter-md py-gutter-sm rounded bg-surface-terminal border border-border-subtle font-mono text-mono-sm text-on-surface"
                  />
                </label>

                <div className="grid grid-cols-1 sm:grid-cols-2 gap-gutter-md">
                  <label className="flex flex-col gap-gutter-xs">
                    <span className="font-label text-label-md text-on-surface">Framework / Stack</span>
                    <select
                      value={newStack}
                      onChange={(e) =>
                        handleStackChange(e.target.value as 'auto' | 'nodejs' | 'python' | 'flutter')
                      }
                      className="px-gutter-md py-gutter-sm rounded bg-surface-terminal border border-border-subtle font-mono text-mono-sm text-on-surface"
                    >
                      <option value="auto">Choose the Best (Let Agent Decide)</option>
                      <option value="nodejs">nodejs</option>
                      <option value="python">python</option>
                      <option value="flutter">flutter</option>
                    </select>
                  </label>

                  <label className="flex flex-col gap-gutter-xs">
                    <span className="font-label text-label-md text-on-surface">Package Manager</span>
                    <select
                      value={newPm}
                      disabled={newStack === 'auto'}
                      onChange={(e) =>
                        setNewPm(
                          e.target.value as 'auto' | 'npm' | 'pnpm' | 'pip' | 'uv' | 'dart' | 'flutter'
                        )
                      }
                      className="px-gutter-md py-gutter-sm rounded bg-surface-terminal border border-border-subtle font-mono text-mono-sm text-on-surface disabled:opacity-70"
                    >
                      {newStack === 'auto' && <option value="auto">auto (Agent Decide)</option>}
                      {newStack === 'nodejs' && (
                        <>
                          <option value="pnpm">pnpm</option>
                          <option value="npm">npm</option>
                        </>
                      )}
                      {newStack === 'python' && (
                        <>
                          <option value="uv">uv</option>
                          <option value="pip">pip</option>
                        </>
                      )}
                      {newStack === 'flutter' && (
                        <>
                          <option value="flutter">flutter</option>
                          <option value="dart">dart</option>
                        </>
                      )}
                    </select>
                  </label>
                </div>

                {newStack === 'auto' && (
                  <p className="font-body text-body-sm text-on-surface-muted bg-surface-subtle border border-border-subtle rounded p-gutter-sm">
                    Agent akan memilih arsitektur &amp; framework paling sesuai saat menyusun{' '}
                    <code>implementation_plan.md</code>, lalu memperbarui metadata stack ke Hub sebelum coding.
                  </p>
                )}

                <label className="flex flex-col gap-gutter-xs">
                  <span className="font-label text-label-md text-on-surface">Agent Task Prompt</span>
                  <textarea
                    rows={3}
                    required
                    value={newPrompt}
                    onChange={(e) => setNewPrompt(e.target.value)}
                    className="px-gutter-md py-gutter-sm rounded bg-surface-terminal border border-border-subtle font-body text-body-sm text-on-surface"
                  />
                </label>
              </>
            ) : (
              <>
                <div className="grid grid-cols-1 sm:grid-cols-2 gap-gutter-md">
                  <label className="flex flex-col gap-gutter-xs">
                    <span className="font-label text-label-md text-on-surface">
                      Paket `.agpack.zip` (Wajib)
                    </span>
                    <input
                      type="file"
                      accept=".zip"
                      required
                      onChange={(e) => setHandoffZipFile(e.target.files?.[0] || null)}
                      className="px-gutter-sm py-1.5 rounded bg-surface-terminal border border-border-subtle font-mono text-mono-sm text-on-surface"
                    />
                  </label>
                  <label className="flex flex-col gap-gutter-xs">
                    <span className="font-label text-label-md text-on-surface">
                      File `.sha256` (Opsional)
                    </span>
                    <input
                      type="file"
                      accept=".sha256,.txt"
                      onChange={(e) => setHandoffShaFile(e.target.files?.[0] || null)}
                      className="px-gutter-sm py-1.5 rounded bg-surface-terminal border border-border-subtle font-mono text-mono-sm text-on-surface"
                    />
                  </label>
                </div>

                <label className="flex flex-col gap-gutter-xs">
                  <span className="font-label text-label-md text-on-surface">
                    Resume Instruction (Catatan Lanjutan Opsional)
                  </span>
                  <textarea
                    rows={2}
                    value={handoffResumePrompt}
                    onChange={(e) => setHandoffResumePrompt(e.target.value)}
                    placeholder="Contoh: Lanjutkan langkah 3 di task.md dan perbaiki unit test API."
                    className="px-gutter-md py-gutter-sm rounded bg-surface-terminal border border-border-subtle font-body text-body-sm text-on-surface"
                  />
                </label>

                <div className="p-gutter-sm rounded bg-surface-subtle border border-border-subtle flex flex-col gap-gutter-xs">
                  <span className="font-label text-label-sm text-on-surface">
                    1-Klik Perintah Handoff Windows 11 (CLI):
                  </span>
                  <div className="flex items-center justify-between gap-gutter-sm bg-surface-terminal border border-border-subtle rounded p-gutter-xs">
                    <code className="font-mono text-mono-sm text-on-surface-terminal overflow-x-auto whitespace-nowrap">
                      {handoffOneClickCmd}
                    </code>
                    <button
                      type="button"
                      onClick={() => {
                        void navigator.clipboard?.writeText(handoffOneClickCmd);
                        setCopiedHandoffCmd(true);
                        window.setTimeout(() => setCopiedHandoffCmd(false), 1600);
                      }}
                      className="shrink-0 px-gutter-sm py-1 rounded bg-surface-elevated border border-border-subtle font-label text-label-sm text-on-surface hover:bg-surface-hover"
                    >
                      {copiedHandoffCmd ? 'Copied!' : 'Copy'}
                    </button>
                  </div>
                </div>
              </>
            )}

            <div className="flex items-center justify-end gap-gutter-sm pt-gutter-sm border-t border-border-subtle">
              <button
                type="button"
                onClick={() => setSendModalOpen(false)}
                className="px-gutter-md py-gutter-sm rounded bg-surface-hover border border-border-subtle font-label text-label-lg"
              >
                Cancel
              </button>
              <button
                type="submit"
                disabled={actionBusy}
                className="px-gutter-lg py-gutter-sm rounded bg-primary text-on-primary font-label text-label-lg"
              >
                {actionBusy
                  ? 'Dispatching...'
                  : sendTab === 'handoff'
                  ? 'Upload & Resume Handoff'
                  : 'Queue Job'}
              </button>
            </div>
          </form>
        </div>
      )}

      {/* Dialog Konfirmasi Cancel Queue / Abort Job */}
      {cancelConfirmOpen && selectedJob && (
        <div className="fixed inset-0 z-50 bg-surface/90 flex items-center justify-center p-gutter-lg">
          <div
            role="dialog"
            aria-labelledby="cancel-job-title"
            className="w-full max-w-md bg-surface-elevated border border-halt rounded-lg p-gutter-xl flex flex-col gap-gutter-md"
          >
            <h2 id="cancel-job-title" className="font-headline text-headline-md text-on-surface">
              {selectedJob.state === 'QUEUED' ? 'Batalkan Antrean Job?' : 'Hentikan Job Aktif?'}
            </h2>
            <p className="font-body text-body-sm text-on-surface-muted">
              Job <strong>{selectedJob.project_name}</strong> ({selectedJob.job_id}) saat ini
              berstatus <code>{selectedJob.state}</code>.
              {selectedJob.state !== 'QUEUED' &&
                ' Node Agent akan menerima sinyal abort dan membebaskan worker kembali ke IDLE.'}
            </p>
            <input
              type="text"
              value={cancelReason}
              onChange={(e) => setCancelReason(e.target.value)}
              placeholder="Alasan pembatalan (opsional)"
              className="px-gutter-md py-gutter-sm rounded bg-surface-terminal border border-border-subtle font-body text-body-sm text-on-surface"
            />
            <div className="flex items-center justify-end gap-gutter-sm">
              <button
                type="button"
                onClick={() => {
                  setCancelConfirmOpen(false);
                  setCancelReason('');
                }}
                className="px-gutter-md py-gutter-sm rounded bg-surface-hover border border-border-subtle font-label text-label-md"
              >
                Kembali
              </button>
              <button
                type="button"
                disabled={actionBusy}
                onClick={() => void handleConfirmCancelJob()}
                className="px-gutter-md py-gutter-sm rounded bg-halt text-on-halt font-label text-label-md"
              >
                {actionBusy ? 'Membatalkan...' : 'Konfirmasi Batalkan'}
              </button>
            </div>
          </div>
        </div>
      )}

      {/* Modal: Outbox / Pull & Re-Scaffold */}
      {outboxOpen && (
        <div className="fixed inset-0 z-40 bg-surface/90 flex items-center justify-center p-gutter-lg">
          <div className="w-full max-w-2xl bg-surface-elevated border border-border-strong rounded-lg p-gutter-xl flex flex-col gap-gutter-md">
            <header className="flex items-center justify-between border-b border-border-subtle pb-gutter-sm">
              <div>
                <h2 className="font-headline text-headline-md text-on-surface">
                  Outbox Artifacts (/srv/ag/workspaces/outbox)
                </h2>
                <p className="font-body text-body-sm text-on-surface-muted">
                  Paket `.agpack.zip` terverifikasi SHA-256 yang siap di-pull ke Main Device
                </p>
              </div>
              <button
                type="button"
                onClick={() => setOutboxOpen(false)}
                className="text-on-surface-muted hover:text-on-surface"
              >
                <span className="material-symbols-outlined">close</span>
              </button>
            </header>

            {outboxList.length === 0 ? (
              <div className="p-gutter-lg rounded bg-surface-terminal border border-border-subtle font-mono text-mono-sm text-on-surface-muted">
                Belum ada paket di outbox/ yang berstatus READY_FOR_PULL.
              </div>
            ) : (
              <div className="flex flex-col gap-gutter-sm max-h-80 overflow-y-auto">
                {outboxList.map((art) => (
                  <div
                    key={`${art.job_id}-${art.filename}`}
                    className="p-gutter-md rounded bg-surface-subtle border border-border-subtle flex flex-wrap items-center justify-between gap-gutter-sm"
                  >
                    <div className="flex flex-col gap-0.5 min-w-0">
                      <span className="font-mono text-mono-md text-on-surface truncate">
                        {art.filename}
                      </span>
                      <span className="font-mono text-mono-sm text-on-surface-muted tabular-nums">
                        state: {art.state} · sha256: {(art.sha256 || 'pending').slice(0, 16)}...
                      </span>
                    </div>
                    <div className="flex items-center gap-gutter-xs">
                      <a
                        href={api.getArtifactDownloadUrl(art.job_id)}
                        target="_blank"
                        rel="noreferrer"
                        className="px-gutter-md py-gutter-xs rounded bg-primary text-on-primary font-label text-label-md"
                      >
                        Download .agpack.zip
                      </a>
                      {art.state === 'READY_FOR_PULL' && art.sha256 && (
                        <button
                          type="button"
                          onClick={() => void handleAckPull(art)}
                          className="px-gutter-md py-gutter-xs rounded bg-healthy text-on-healthy font-label text-label-md"
                        >
                          Ack Pull
                        </button>
                      )}
                    </div>
                  </div>
                ))}
              </div>
            )}
          </div>
        </div>
      )}
    </div>
  );
};
