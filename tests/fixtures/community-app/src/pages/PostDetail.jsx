import { useState } from "react";
import CommentApi from "../api/CommentApi";
import PostApi from "../api/PostApi";
import { toggleBookmark } from "../api/bookmarks";

export default function PostDetail() {
  const [text, setText] = useState("");
  const [isLiking, setIsLiking] = useState(false);
  const reportReasons = [
    "광고",
    "욕설",
    "도배",
  ];
  const onDelete = async () => {
    const ok = window.confirm("삭제하시겠습니까?");
    if (!ok) return;
    try {
      await PostApi.remove(1);
      alert("삭제되었습니다.");
    } catch (error) {
      alert("삭제에 실패했습니다.");
    }
  };
  const onBookmark = async () => {
    const on = await toggleBookmark(1);
    if (on) {
      alert("북마크에 추가되었습니다.");
    } else {
      alert("북마크가 해제되었습니다.");
    }
  };
  const onComment = async () => {
    if (text.trim()) {
      await CommentApi.add({ text });
    }
  };
  const onLike = async () => {
    if (isLiking) return;
    setIsLiking(true);
  };
  const onReport = () => {
    const saved = JSON.parse(localStorage.getItem("reportedPosts") || "[]");
    localStorage.setItem("reportedPosts", JSON.stringify(saved));
  };
  return <div />;
}
