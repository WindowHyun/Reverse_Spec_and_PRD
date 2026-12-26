import { BrowserRouter, Routes, Route } from "react-router-dom";
import Header from "./components/Header";
import NavBar from "./components/NavBar";
import Feed from "./pages/Feed";
import PostDetail from "./pages/PostDetail";
import WritePost from "./pages/WritePost";
import SignIn from "./pages/SignIn";
import Me from "./pages/Me";

export default function App() {
  return (
    <BrowserRouter>
      <Header />
      <Routes>
        <Route path="/" element={<Feed />} />
        <Route path="/posts/:id" element={<PostDetail />} />
        <Route path="/posts/new" element={<WritePost />} />
        <Route path="/signIn" element={<SignIn />} />
        <Route path="/me" element={<Me />} />
      </Routes>
      <NavBar />
    </BrowserRouter>
  );
}
