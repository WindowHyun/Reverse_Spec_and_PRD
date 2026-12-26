import { useState } from "react";
import { Link } from "react-router-dom";
import { useMediaQuery } from "react-responsive";
import PostApi from "../api/PostApi";
import WriteButton from "../components/WriteButton";

const userId = localStorage.getItem("userId") || "guest";
const pageSize = 20;

const timeAgo = (diff) => {
  if (diff < 60) return `${diff}초 전`;
  if (diff < 3600) return `${Math.floor(diff / 60)}분 전`;
  return "오래 전";
};

export default function Feed() {
  const isMobile = useMediaQuery({ query: "(max-width: 768px)" });
  const [selected, setSelected] = useState("전체");
  const categories = ["전체", "자유", "요리"];
  return (
    <div>
      <WriteButton />
      {categories.map((c) => (
        <button key={c} className={selected === c ? "chip chip-active" : "chip"}
                style={{ border: selected === c ? "2px solid #000" : "1px solid #ccc" }}
                onClick={() => setSelected(c)}>{c}</button>
      ))}
      <Link to={`/posts/${1}`}>보기</Link>
    </div>
  );
}
