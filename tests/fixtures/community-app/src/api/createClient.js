import axios from "axios";
const createClient = (prefix = "") => {
  const instance = axios.create({
    baseURL: `http://api.example.test:8000/api${prefix}`,
  });
  instance.interceptors.response.use(r => r, error => {
    if (error.response && error.response.status === 401) {
      window.location.href = "http://app.example.test/expired";
    }
    return Promise.reject(error);
  });
  return instance;
};
export default createClient;
