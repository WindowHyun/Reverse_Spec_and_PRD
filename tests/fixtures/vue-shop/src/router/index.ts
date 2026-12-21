import { createRouter, createWebHistory } from "vue-router";
import { useAuthStore } from "../stores/auth";
const routes = [
  { path: "/", name: "home", component: () => import("../views/HomeView.vue") },
  { path: "/login", name: "login", component: () => import("../views/LoginView.vue") },
  { path: "/mypage", name: "mypage", component: () => import("../views/MyPage.vue"), meta: { requiresAuth: true } },
  { path: "/admin", component: () => import("../views/AdminView.vue"), meta: { requiresAuth: true, role: "admin" } },
];
const router = createRouter({ history: createWebHistory(), routes });
router.beforeEach((to) => {
  const auth = useAuthStore();
  if (to.meta.requiresAuth && !auth.token) return { name: "login", query: { redirect: to.fullPath } };
  if (to.meta.role && auth.role !== to.meta.role) return "/";
});
export default router;
