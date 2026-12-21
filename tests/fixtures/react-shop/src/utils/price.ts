export const FREE_SHIPPING_OVER = 30000;
export const BASE_SHIPPING = 2500;
export const JEJU_EXTRA = 3000;
export function calcShipping(total: number, zip: string, grade: "VIP" | "NORMAL") {
  if (grade === "VIP") return 0;
  let fee = total >= FREE_SHIPPING_OVER ? 0 : BASE_SHIPPING;
  if (zip.startsWith("63")) fee += JEJU_EXTRA;
  return fee;
}
export function discountRate(grade: string) {
  switch (grade) {
    case "VIP": return 0.1;
    case "GOLD": return 0.05;
    default: return 0;
  }
}
