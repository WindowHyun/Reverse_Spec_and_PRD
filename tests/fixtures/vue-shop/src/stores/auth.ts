import { defineStore } from "pinia";
export const useAuthStore = defineStore("auth", { state: () => ({ token: "", role: "user" }), actions: { setToken(t: string) { this.token = t; } } });
