import { useState } from "react";
export default function WritePost() {
  const [title, setTitle] = useState("");
  const [name, setName] = useState("");
  const onName = (e) => {
    const next = e.target.value.trim();
    if (next.length <= 8) {
      setName(next);
    }
  };
  return (
    <div>
      <button type="submit" onClick={() => send(title)}>등록</button>
      <form>
        <input type="text" value={title} onChange={(e) => setTitle(e.target.value)} required />
      </form>
    </div>
  );
}
