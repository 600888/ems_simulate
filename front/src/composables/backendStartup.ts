import { computed, ref } from "vue";
import type { BackendHealth } from "@/utils/tauri";

export const backendHealth = ref<BackendHealth | null>();

// Device views issue requests as soon as they mount. Mount them once the
// controller is ready so a long startup does not consume their HTTP timeouts.
export const deviceStartupBlocked = computed(() => {
  const status = backendHealth.value?.status;
  return status !== "ok" && status !== "busy";
});
