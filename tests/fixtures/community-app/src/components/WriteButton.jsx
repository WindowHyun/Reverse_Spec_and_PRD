import { useNavigate } from "react-router-dom";
export default function WriteButton() {
  const navigate = useNavigate();
  return <button onClick={() => navigate("/posts/new")}>글쓰기</button>;
}
