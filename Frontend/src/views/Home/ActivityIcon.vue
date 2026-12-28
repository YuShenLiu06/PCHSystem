<script setup lang="ts">
defineProps<{ kind: 'construction' | 'materials' | 'joined' }>()
</script>

<template>
  <svg viewBox="0 0 24 24" width="20" height="20" fill="none" stroke="currentColor"
    stroke-width="1.7" stroke-linejoin="round" stroke-linecap="round" aria-hidden="true">
    <g v-if="kind === 'construction'">
      <path d="M12 2 22 7.5v9L12 22 2 16.5v-9L12 2Z" />
      <path d="m2 7.5 10 5.5 10-5.5M12 13v9" />
    </g>
    <g v-else-if="kind === 'materials'">
      <path d="M3 10V6a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2v4M3 10v9a1 1 0 0 0 1 1h16a1 1 0 0 0 1-1v-9M3 10h7m4 0h7" />
      <rect x="10" y="8.5" width="4" height="5" rx=".5" />
    </g>
    <g v-else>
      <circle cx="9" cy="7.5" r="4" />
      <path d="M2 20a7 7 0 0 1 14 0m0-10h6m-3-3v6" />
    </g>
  </svg>
</template>
