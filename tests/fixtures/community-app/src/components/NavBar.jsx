import { Link } from "react-router-dom";
export default function NavBar() {
  return (
    <nav>
      <Link to = "/Me">내 정보</Link>
      <Link to = "/chat">채팅</Link>
    </nav>
  );
}
