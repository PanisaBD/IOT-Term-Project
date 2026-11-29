export default function Notice({ error, children }) {
  if (error) {
    return (
      <p className="notice notice--error">
        Could not reach the backend ({error.message}). Is FastAPI running on port 8000?
      </p>
    );
  }
  return <p className="notice">{children}</p>;
}
