import { http } from "./client";
import type { Order } from "../types";
export const fetchOrders = (page: number) => http.get<Order[]>("/v1/orders", { params: { page } });
export const cancelOrder = (id: number) => http.post(`/v1/orders/${id}/cancel`);
export const createOrder = (body: unknown) => http.post<Order>("/v1/orders", body);
export const applyCoupon = (code: string) => http.post("/v1/coupons/apply", { code });
export const deleteUser = (id: number) => http.delete(`/v1/admin/users/${id}`);
