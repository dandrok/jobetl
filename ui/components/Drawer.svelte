<script lang="ts">
  import type { StoredJob } from "../types";
  import { fly, fade } from "svelte/transition";
  import { cubicOut } from "svelte/easing";
  import { focusTrap } from "../actions/focusTrap";

  interface Props {
    job: StoredJob | null;
    isOpen: boolean;
    onClose: () => void;
    onToggleApply: (id: string, isApplied: boolean) => void;
    onToggleNotInterested: (id: string, isNotInterested: boolean) => void;
  }

  let { job, isOpen, onClose, onToggleApply, onToggleNotInterested }: Props = $props();

  let lastNonNullJob = $state<StoredJob | null>(null);

  $effect(() => {
    if (job) {
      lastNonNullJob = job;
    }
  });

  const activeJob = $derived(job || lastNonNullJob);
</script>

{#if isOpen}
  <!-- Backdrop -->
  <div
    class="fixed inset-0 bg-black/50 backdrop-blur-sm z-[999]"
    onclick={onClose}
    aria-hidden="true"
    transition:fade={{ duration: 300 }}
  ></div>

  <!-- Drawer -->
  <div
    use:focusTrap
    tabindex="-1"
    class="fixed top-0 right-0 w-[650px] max-w-[100vw] h-screen bg-(--bg-base) shadow-[-20px_0_50px_rgba(0,0,0,0.3)] z-[1000] flex flex-col border-l border-(--border-subtle) transform-gpu outline-none"
    role="dialog"
    aria-modal="true"
    aria-labelledby="drawTitle"
    transition:fly={{ x: "100%", duration: 400, easing: cubicOut }}
  >
    <div class="p-8 lg:p-10 border-b border-(--border-subtle) relative bg-(--bg-surface)">
      <button
        class="absolute top-6 right-6 bg-(--bg-base) border border-(--border-subtle) text-(--text-secondary) p-2.5 rounded-lg hover:text-(--text-primary) hover:border-(--text-primary) transition-colors duration-200 flex items-center justify-center cursor-pointer"
        onclick={onClose}
        aria-label="Close details panel"
      >
        <svg
          width="20"
          height="20"
          viewBox="0 0 24 24"
          fill="none"
          stroke="currentColor"
          stroke-width="2"
        >
          <line x1="18" y1="6" x2="6" y2="18"></line>
          <line x1="6" y1="6" x2="18" y2="18"></line>
        </svg>
      </button>
      <div class="text-[0.95rem] font-medium uppercase tracking-wider text-(--text-tertiary) mb-3">
        {activeJob?.company}
      </div>
      <h2
        class="font-serif text-3xl lg:text-4xl text-(--text-primary) mb-6 pr-12 leading-tight tracking-tight"
        id="drawTitle"
      >
        {activeJob?.title}
      </h2>

      <div class="flex flex-wrap gap-2">
        {#if activeJob?.matchScore != null}
          <div
            class="bg-(--bg-base) border border-(--border-subtle) px-3 py-1.5 rounded-md text-xs font-medium text-(--success)"
          >
            {Math.round(activeJob.matchScore * 100)}%
          </div>
        {/if}
        <div
          class="bg-(--bg-base) border border-(--border-subtle) px-3 py-1.5 rounded-md text-xs font-medium text-(--text-secondary)"
        >
          {activeJob?.source}
        </div>
        {#if activeJob?.location}
          <div
            class="bg-(--bg-base) border border-(--border-subtle) px-3 py-1.5 rounded-md text-xs font-medium text-(--text-secondary)"
          >
            {activeJob.location}
          </div>
        {/if}
        {#if activeJob?.salaryText}
          <div
            class="bg-(--bg-base) border border-(--border-subtle) px-3 py-1.5 rounded-md text-xs font-medium text-(--text-secondary)"
          >
            {activeJob.salaryText}
          </div>
        {/if}
      </div>
    </div>

    <div class="p-8 lg:p-10 overflow-y-auto flex-1">
      <div class="flex flex-wrap items-center gap-6 mb-8">
        <label
          class="flex items-center gap-2 font-medium text-base cursor-pointer text-(--text-primary)"
        >
          <input
            type="checkbox"
            checked={activeJob?.isApplied}
            onchange={(e) => {
              if (activeJob) onToggleApply(activeJob.externalId, e.currentTarget.checked);
            }}
            class="w-5 h-5 accent-(--accent) cursor-pointer rounded"
          />
          CV Sent / Applied
        </label>

        <label
          class="flex items-center gap-2 font-medium text-base cursor-pointer text-(--text-primary)"
        >
          <input
            type="checkbox"
            checked={activeJob?.isNotInterested}
            onchange={(e) => {
              if (activeJob) onToggleNotInterested(activeJob.externalId, e.currentTarget.checked);
            }}
            class="w-5 h-5 accent-(--danger) cursor-pointer rounded"
          />
          Not Interested
        </label>
      </div>

      <div
        class="text-xs uppercase tracking-wider text-(--text-tertiary) mb-5 font-semibold flex items-center gap-2"
      >
        <svg
          width="14"
          height="14"
          viewBox="0 0 24 24"
          fill="none"
          stroke="currentColor"
          stroke-width="2"
        >
          <circle cx="12" cy="12" r="10"></circle><path d="M12 16v-4"></path><path d="M12 8h.01"
          ></path>
        </svg>
        DeepSeek Analysis
      </div>

      <div
        class="font-serif text-lg leading-relaxed text-(--text-primary) mb-12 whitespace-pre-wrap"
      >
        {#if activeJob?.matchReason}
          {activeJob.matchReason}
        {:else}
          No analysis available.
        {/if}
      </div>

      {#if activeJob?.url}
        <a
          href={activeJob.url.startsWith("http") ? activeJob.url : "#"}
          target="_blank"
          rel="noopener noreferrer"
          class="inline-flex items-center gap-2 bg-(--text-primary) text-(--bg-base) px-6 py-3.5 rounded-lg text-[0.95rem] font-medium hover:opacity-90 transition-opacity duration-200"
        >
          View Original Posting
          <svg
            width="14"
            height="14"
            viewBox="0 0 24 24"
            fill="none"
            stroke="currentColor"
            stroke-width="2"
          >
            <path d="M18 13v6a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V8a2 2 0 0 1 2-2h6"></path>
            <polyline points="15 3 21 3 21 9"></polyline>
            <line x1="10" y1="14" x2="21" y2="3"></line>
          </svg>
        </a>
      {/if}
    </div>
  </div>
{/if}
