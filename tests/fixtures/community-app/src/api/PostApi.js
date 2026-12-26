import makeClient from "./createClient";
class PostApi {
  constructor() {
    this.axios = makeClient("/posts");
  }
  async fetchPage(page) {
    let url = `/list?page=${page}`;
    return this.axios.get(url);
  }
  create(form) { return this.axios.post("/create", form); }
  remove(id) { return this.axios.delete(`/delete/${id}`); }
}
export default new PostApi();
