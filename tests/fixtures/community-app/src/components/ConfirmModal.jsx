export default function ConfirmModal({ Content, onClose }) {
  return <div>{Content}<button onClick={onClose}>확인</button></div>;
}
