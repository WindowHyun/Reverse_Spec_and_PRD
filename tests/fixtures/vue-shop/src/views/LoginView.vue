<script setup lang="ts">
import { ref } from "vue";
import { useRouter } from "vue-router";
import axios from "axios";
import { useAuthStore } from "../stores/auth";
const router = useRouter();
const auth = useAuthStore();
const id = ref(""); const pw = ref(""); const error = ref("");
async function submit() {
  if (!id.value) { error.value = "아이디를 입력하세요"; return; }
  if (pw.value.length < 6) { error.value = "비밀번호는 6자 이상"; return; }
  try {
    const res = await axios.post("/api/login", { id: id.value, pw: pw.value });
    auth.setToken(res.data.token);
    router.push("/mypage");
  } catch (e) {
    error.value = "로그인에 실패했습니다";
    alert("로그인 실패: 아이디/비밀번호를 확인하세요.");
  }
}
</script>
<template>
  <div class="login">
    <h1>로그인</h1>
    <input v-model="id" placeholder="아이디" />
    <input v-model="pw" type="password" placeholder="비밀번호" />
    <p v-if="error" class="err">{{ error }}</p>
    <button :disabled="!id || !pw" @click="submit">로그인</button>
    <router-link to="/signup">회원가입</router-link>
  </div>
</template>
