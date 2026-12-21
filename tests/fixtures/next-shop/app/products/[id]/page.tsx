export default async function ProductPage({ params }: any) {
  const res = await fetch(`https://api.example.com/products/${params.id}`);
  return <div>상품 상세</div>;
}
