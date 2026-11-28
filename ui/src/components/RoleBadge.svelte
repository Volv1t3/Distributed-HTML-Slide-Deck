<script lang="ts">
  import type { Role } from "../lib/types";

  let { role }: { role: Role } = $props();
  const labels: Record<Role, string> = { OWNER: "Owner", EDIT: "Can edit", VIEW: "Can view" };
</script>

<span class={`badge ${role.toLowerCase()}`}>{labels[role]}</span>

<style>
  .badge {
    display: inline-block;
    font-family: var(--display);
    font-stretch: 112%;
    font-size: 0.7rem;
    font-weight: 700;
    letter-spacing: 0.06em;
    text-transform: uppercase;
    padding: 0.12rem 0.45rem;
    border-radius: 3px;
    border: 1.5px solid var(--ink);
    white-space: nowrap;
  }
  .owner { background: var(--ink); color: var(--surface); }
  .edit { background: var(--surface); color: var(--ink); }
  .view { background: transparent; color: var(--graphite); border-color: var(--graphite); border-style: dashed; }
</style>
