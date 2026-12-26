import axios from "axios";
export default function OldList() {
  const load = () => axios.get("http://old.example.test/api/legacy-list");
  const x = () => alert("옛 화면 안내입니다.");
  return <div />;
}
