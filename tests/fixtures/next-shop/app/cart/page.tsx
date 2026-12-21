"use client";
import { useRouter } from "next/navigation";
export default function Cart() { const r = useRouter(); return <button onClick={() => r.push("/checkout")}>주문하기</button>; }
