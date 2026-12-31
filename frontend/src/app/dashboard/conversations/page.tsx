"use client";

import { useEffect, useState } from "react";
import { api } from "@/lib/api";
import { DataTable, StatusBadge, SearchInput, FilterSelect, Pagination, LoadingState, ErrorState, Modal } from "@/components/dashboard";

interface Conversation {
  conversation_id: string;
  tenant_id: string;
  customer_id: string;
  ticket_id?: string;
  subject: string;
  status: string;
  created_at: string;
  updated_at: string;
}

interface Message {
  message_id: string;
  sender_type: string;
  content: string;
}

const STATUS_OPTIONS = [
  { value: "", label: "All Statuses" },
  { value: "open", label: "Open" },
  { value: "closed", label: "Closed" },
];

export default function ConversationsPage() {
  const [conversations, setConversations] = useState<Conversation[]>([]);
  const [total, setTotal] = useState(0);
  const [page, setPage] = useState(1);
  const [pageSize, setPageSize] = useState(25);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [search, setSearch] = useState("");
  const [statusFilter, setStatusFilter] = useState("");
  const [messages, setMessages] = useState<Message[] | null>(null);

  const openConversation = async (conv: Conversation) => {
    try {
      const detail = await api.request<{ messages: Message[] }>(`/chat/conversations/${conv.conversation_id}`);
      setMessages(detail.messages);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load conversation");
    }
  };

  const fetchConversations = async () => {
    try {
      setLoading(true);
      // Backend doesn't support pagination for conversations
      const data = await api.request<Conversation[]>(`/chat/conversations`);
      // Apply client-side filtering and pagination
      let filtered = data;
      if (search) {
        const searchLower = search.toLowerCase();
        filtered = filtered.filter(c =>
          c.subject.toLowerCase().includes(searchLower) ||
          c.customer_id.toLowerCase().includes(searchLower) ||
          c.conversation_id.toLowerCase().includes(searchLower)
        );
      }
      if (statusFilter) {
        filtered = filtered.filter(c => c.status === statusFilter);
      }
      setTotal(filtered.length);
      const start = (page - 1) * pageSize;
      const end = start + pageSize;
      setConversations(filtered.slice(start, end));
      setError(null);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load conversations");
    } finally {
      setLoading(false);
    }
  };

  // eslint-disable-next-line react-hooks/set-state-in-effect, react-hooks/exhaustive-deps
  useEffect(() => {
    // eslint-disable-next-line react-hooks/set-state-in-effect
    fetchConversations();
  }, [page, pageSize, search, statusFilter]);

  const columns = [
    { key: "conversation_id", header: "ID", render: (c: Conversation) => <code className="text-sm" title={c.conversation_id}>{c.conversation_id.slice(0, 8)}</code> },
    { key: "subject", header: "Subject", render: (c: Conversation) => c.subject || "New conversation" },
    { key: "status", header: "Status", render: (c: Conversation) => <StatusBadge status={c.status} /> },
    { key: "customer_id", header: "Customer" },
    { key: "ticket_id", header: "Ticket", render: (c: Conversation) => c.ticket_id ? <code className="text-sm">{c.ticket_id}</code> : "—" },
    { key: "created_at", header: "Created", render: (c: Conversation) => new Date(c.created_at).toLocaleDateString() },
    { key: "updated_at", header: "Updated", render: (c: Conversation) => new Date(c.updated_at).toLocaleDateString() },
  ];

  if (loading) {
    return (
      <>
        <LoadingState message="Loading conversations..." />
      </>
    );
  }

  if (error) {
    return (
      <>
        <ErrorState message={error} onRetry={fetchConversations} />
      </>
    );
  }

  const totalPages = Math.ceil(total / pageSize);

  return (
    <>
      <div className="space-y-6">
        <div className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-4">
          <div>
            <h1 className="text-2xl font-bold text-gray-900">Conversations</h1>
            <p className="text-gray-600 mt-1">View and manage customer conversations</p>
          </div>
        </div>

        <div className="bg-white rounded-xl border border-gray-200 p-4">
          <div className="grid grid-cols-1 sm:grid-cols-3 gap-4 mb-6">
            <SearchInput value={search} onChange={setSearch} placeholder="Search conversations..." />
            <FilterSelect label="Status" options={STATUS_OPTIONS} value={statusFilter} onChange={setStatusFilter} />
            <div>
              <label className="block text-sm font-medium text-gray-700 mb-1">Page Size</label>
              <select
                value={pageSize}
                onChange={(e) => {
                  setPageSize(Number(e.target.value));
                  setPage(1);
                }}
                className="w-full px-3 py-2 border border-gray-300 rounded-lg text-sm focus:outline-none focus:ring-2 focus:ring-blue-500"
              >
                <option value={10}>10 per page</option>
                <option value={25}>25 per page</option>
                <option value={50}>50 per page</option>
                <option value={100}>100 per page</option>
              </select>
            </div>
          </div>

          <DataTable
            data={conversations}
            columns={columns}
            keyExtractor={(c) => c.conversation_id}
            emptyMessage="No conversations found"
            onRowClick={openConversation}
          />

          <Pagination
            currentPage={page}
            totalPages={Math.ceil(total / pageSize)}
            onPageChange={setPage}
            showPageSize
            pageSize={pageSize}
            onPageSizeChange={setPageSize}
          />
        </div>

        <Modal isOpen={messages !== null} onClose={() => setMessages(null)} title="Conversation" size="lg">
          <div className="space-y-3">
            {messages?.length === 0 && <p className="text-gray-600">No messages yet</p>}
            {messages?.map((m) => (
              <div key={m.message_id} className={`rounded-lg p-3 text-sm ${m.sender_type === "CUSTOMER" ? "bg-gray-100" : "bg-blue-50"}`}>
                <p className="font-medium text-gray-900">{m.sender_type === "CUSTOMER" ? "Customer" : "AI agent"}</p>
                <p className="mt-1 whitespace-pre-wrap text-gray-700">{m.content}</p>
              </div>
            ))}
          </div>
        </Modal>
      </div>
      </>
  );
}
