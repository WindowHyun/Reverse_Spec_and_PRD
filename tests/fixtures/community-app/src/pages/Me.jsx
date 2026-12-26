import { useState } from "react";
import { useNavigate } from "react-router-dom";
import ConfirmModal from "../components/ConfirmModal";
import { ReactComponent as LogoIcon } from "../logo.svg";
export default function Me() {
  const [open, setOpen] = useState(false);
  const navigate = useNavigate();
  const out = () => navigate("/signin");
  const id = localStorage.getItem("user_id");
  return (
    <div>
      {open && (
        <ConfirmModal
          Content={"등록되었습니다."}
          onClose={() => setOpen(false)}
        />
      )}
    </div>
  );
}
