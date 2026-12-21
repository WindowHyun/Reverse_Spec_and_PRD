import { createSlice, PayloadAction } from "@reduxjs/toolkit";
export const MAX_QTY_PER_ITEM = 10;
export const MIN_ORDER_AMOUNT = 10000;
const cartSlice = createSlice({
  name: "cart",
  initialState: { items: [] as any[], coupon: null as string | null },
  reducers: {
    addItem(state, action: PayloadAction<any>) {
      const ex = state.items.find(i => i.id === action.payload.id);
      if (ex) { ex.qty = Math.min(ex.qty + 1, MAX_QTY_PER_ITEM); } else state.items.push({ ...action.payload, qty: 1 });
    },
    clear(state) { state.items = []; },
  },
});
export const { addItem, clear } = cartSlice.actions;
export default cartSlice.reducer;
