import createClient from "./createClient";
class CommentApi {
  constructor() {
    this.axios = createClient("/comments");
  }
  list(postId) { return this.axios.get(`/posts/${postId}`); }
  add(body) { return this.axios.post("/create", body); }
}
export default new CommentApi();
