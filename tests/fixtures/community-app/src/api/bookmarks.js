import axios from "axios";
const BASE_URL = "http://api.example.test:8000/api";
export const toggleBookmark = (postId) => axios.post(`${BASE_URL}/bookmarks/${postId}/toggle`);
