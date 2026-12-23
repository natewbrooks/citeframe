/** Previous and next buttons for an offset-paged list. */
export function Pager({ offset, pageSize, shown, total, onOffset }: {
  offset: number; pageSize: number; shown: number; total: number; onOffset: (offset: number) => void;
}) {
  if (total <= pageSize) return null;
  return (
    <p>
      Showing {offset + 1} to {offset + shown} of {total}.{' '}
      <button type="button" disabled={offset === 0} onClick={() => onOffset(Math.max(0, offset - pageSize))}>Previous</button>
      <button type="button" disabled={offset + pageSize >= total} onClick={() => onOffset(offset + pageSize)}>Next</button>
    </p>
  );
}
