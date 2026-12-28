<script setup lang="ts">
import { useRoute } from 'vue-router'
import './identity/identity.css'

const route = useRoute()
</script>

<template>
  <section class="pch-identity pch-identity--status" aria-labelledby="not-found-title">
    <header class="pch-identity__head">
      <h1 id="not-found-title">找不到页面</h1>
      <p class="pch-identity__lead"><code>{{ route.path }}</code></p>
    </header>
    <RouterLink class="pch-identity__link" to="/me" replace>返回首页</RouterLink>
  </section>
</template>
