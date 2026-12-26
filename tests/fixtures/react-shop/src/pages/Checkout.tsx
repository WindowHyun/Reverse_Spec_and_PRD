import { useState } from "react";
import { useNavigate } from "react-router-dom";
import { Modal, message } from "antd";
import { useSelector } from "react-redux";
import { useMutation } from "@tanstack/react-query";
import ReactGA from "react-ga4";
import { loadTossPayments } from "@tosspayments/payment-sdk";
import { calcShipping, discountRate } from "../utils/price";
import { createOrder, applyCoupon } from "../api/orders";
import { MIN_ORDER_AMOUNT } from "../store/cartSlice";

export default function Checkout() {
  const items = useSelector((s: any) => s.cart.items);
  const user = useSelector((s: any) => s.auth.user);
  const [zip, setZip] = useState("");
  const [agree, setAgree] = useState(false);
  const navigate = useNavigate();
  const subtotal = items.reduce((a: number, i: any) => a + i.price * i.qty, 0);
  const shipping = calcShipping(subtotal, zip, user.grade);
  const discount = Math.floor(subtotal * discountRate(user.grade));
  const total = subtotal - discount + shipping;

  const mutation = useMutation({
    mutationFn: createOrder,
    onSuccess: (res) => {
      ReactGA.event("purchase", { value: total, currency: "KRW" });
      navigate(`/orders?new=${res.data.id}`);
    },
    onError: () => message.error("주문 처리 중 오류가 발생했습니다. 잠시 후 다시 시도해주세요."),
  });

  const pay = async () => {
    if (subtotal < MIN_ORDER_AMOUNT) {
      message.warning(`최소 주문금액은 ${MIN_ORDER_AMOUNT.toLocaleString()}원입니다.`);
      return;
    }
    if (!agree) {
      Modal.warning({ title: "약관 동의 필요", content: "구매 조건 및 결제 진행에 동의해주세요." });
      return;
    }
    Modal.confirm({
      title: "결제하시겠습니까?",
      okText: "결제",
      cancelText: "취소",
      onOk: async () => {
        const toss = await loadTossPayments("test_ck_xxxxxxxxxxxxxxxx");
        await toss.requestPayment("카드", { amount: total, orderId: "ORD" + Date.now() });
        mutation.mutate({ items, zip, total });
      },
    });
  };

  if (items.length === 0) return <div>장바구니가 비어있습니다.</div>;

  return (
    <div>
      <h2>주문/결제</h2>
      <input placeholder="우편번호" value={zip} onChange={e => setZip(e.target.value)} />
      <p>상품금액 {subtotal.toLocaleString()}원</p>
      <p>할인 -{discount.toLocaleString()}원</p>
      <p>배송비 {shipping === 0 ? "무료" : `${shipping.toLocaleString()}원`}</p>
      {user.grade === "VIP" && <p>VIP 무료배송 적용</p>}
      <label><input type="checkbox" checked={agree} onChange={e => setAgree(e.target.checked)} /> 구매 조건 확인 및 결제 진행에 동의</label>
      <button onClick={pay} disabled={mutation.isPending || !agree}>{total.toLocaleString()}원 결제하기</button>
    </div>
  );
}
