import { Link, useNavigate } from "react-router-dom";
export default function Header() {
  const navigate = useNavigate();
  return (
    <header>
      <button onClick={() => navigate(-1)}>뒤로</button>
      <Link to="/">홈으로</Link>
    </header>
  );
}
