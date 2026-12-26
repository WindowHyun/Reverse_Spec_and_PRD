import axios from "axios";
export const http = axios.create({ baseURL: process.env.REACT_APP_API_URL });
http.interceptors.response.use(r => r, err => {
  if (err.response?.status === 401) { window.location.href = "/login"; }
  return Promise.reject(err);
});
