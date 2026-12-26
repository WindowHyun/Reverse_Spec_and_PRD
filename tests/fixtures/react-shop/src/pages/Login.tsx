import { useState } from "react";
import { useNavigate } from "react-router-dom";
import { message } from "antd";
import { z } from "zod";
import { http } from "../api/client";
import { useAppDispatch } from "../hooks/redux";

const schema = z.object({
  email: z.string().email("올바른 이메일 형식이 아닙니다."),
  password: z.string().min(8, "비밀번호는 8자 이상이어야 합니다.").max(20, "비밀번호는 20자 이하여야 합니다."),
});

export default function Login() {
  const [form, setForm] = useState({ email: "", password: "" });
  const [fails, setFails] = useState(0);
  const navigate = useNavigate();
  const dispatch = useAppDispatch();

  const onSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    const r = schema.safeParse(form);
    if (!r.success) {
      message.error(r.error.issues[0].message);
      return;
    }
    try {
      const { data } = await http.post("/v1/auth/login", form);
      localStorage.setItem("accessToken", data.token);
      navigate(data.role === "ADMIN" ? "/admin/users" : "/");
    } catch (err: any) {
      setFails(fails + 1);
      if (fails + 1 >= 5) {
        message.warning("로그인 시도 횟수를 초과했습니다. 5분 후 다시 시도해주세요.");
      } else {
        message.error("이메일 또는 비밀번호를 확인해주세요.");
      }
    }
  };

  return (
    <form onSubmit={onSubmit}>
      <h2>로그인</h2>
      <input type="email" placeholder="이메일" onChange={e => setForm({ ...form, email: e.target.value })} />
      <input type="password" placeholder="비밀번호" onChange={e => setForm({ ...form, password: e.target.value })} />
      <button type="submit" disabled={fails >= 5}>로그인</button>
      <a href="/find-password">비밀번호 찾기</a>
    </form>
  );
}
