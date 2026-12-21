import { useQuery } from "@tanstack/react-query";
import { Link } from "react-router-dom";
import { Modal, message } from "antd";
import { fetchOrders, cancelOrder } from "../api/orders";

const CANCELABLE = ["PAID", "PREPARING"];
const STATUS_LABEL: Record<string, string> = { PAID: "결제완료", PREPARING: "상품준비중", SHIPPING: "배송중", DONE: "배송완료", CANCELED: "취소됨" };

export default function OrderList() {
  const { data, isLoading } = useQuery({ queryKey: ["orders"], queryFn: () => fetchOrders(1) });
  if (isLoading) return <div>불러오는 중</div>;
  if (!data?.data.length) return <p>주문 내역이 없습니다.</p>;
  return (
    <ul>
      {data.data.map((o: any) => (
        <li key={o.id}>
          <Link to={`/products/${o.productId}`}>{o.name}</Link>
          <span>{STATUS_LABEL[o.status]}</span>
          {CANCELABLE.includes(o.status) ? (
            <button onClick={() => Modal.confirm({ title: "주문을 취소할까요?", onOk: async () => { await cancelOrder(o.id); message.success("주문이 취소되었습니다."); } })}>주문 취소</button>
          ) : (
            <span>취소 불가</span>
          )}
        </li>
      ))}
    </ul>
  );
}
