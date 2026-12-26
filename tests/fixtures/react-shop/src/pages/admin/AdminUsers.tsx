import { Modal } from "antd";
import { deleteUser } from "../../api/orders";
export default function AdminUsers() {
  return (
    <div>
      <h2>회원 관리</h2>
      {/* <button onClick={() => fetch("/api/old/legacy")}>구버전 삭제</button> */}
      <button onClick={() => Modal.confirm({ title: "회원을 삭제하시겠습니까?", content: "삭제된 회원은 복구할 수 없습니다.", onOk: () => deleteUser(1) })}>삭제</button>
    </div>
  );
}
