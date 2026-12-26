export default function SignIn() {
  const onKakao = () => {
    window.location.href = "http://api.example.test:8000/api/oauth2/authorization/kakao";
  };
  const done = (token) => {
    localStorage.setItem("user_id", token);
  };
  return <button onClick={onKakao}>카카오로 시작</button>;
}
