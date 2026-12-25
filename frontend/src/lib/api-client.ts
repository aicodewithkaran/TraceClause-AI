import axios from 'axios';
import { supabase } from '@/lib/supabase';
import { 
  DocumentExtractResponse, 
  ContractAnalysisResponse, 
  ChatQueryResponse 
} from '@/types/contract';

// Render Free spins down after 15m idle and takes ~45-60s to wake on the first request.
const API_WAKE_TIMEOUT_MS = 70000;

/**
 * Dynamically resolves the API base URL.
 * Automatically falls back to http://localhost:8000/api/v1 if running on localhost
 * and the configured NEXT_PUBLIC_API_URL is empty or contains an unconfigured placeholder.
 */
export function getApiBaseUrl(): string {
  const envUrl = process.env.NEXT_PUBLIC_API_URL?.trim();
  if (typeof window !== 'undefined') {
    const hostname = window.location.hostname;
    const isLocalhost = hostname === 'localhost' || hostname === '127.0.0.1' || hostname === '::1';
    if (isLocalhost) {
      if (
        !envUrl ||
        envUrl.includes('your-render-app') ||
        envUrl.includes('your-railway-app') ||
        envUrl.includes('placeholder')
      ) {
        return 'http://localhost:8000/api/v1';
      }
    } else if (!envUrl) {
      console.error(
        '[API Client] Missing NEXT_PUBLIC_API_URL in production build! ' +
          'Set NEXT_PUBLIC_API_URL in Vercel Environment Variables and redeploy without cache.'
      );
    }
  }
  return envUrl || 'http://localhost:8000/api/v1';
}

async function getAuthHeaders() {
  try {
    const { data } = await supabase.auth.getSession();
    const token = data.session?.access_token;
    if (!token) {
      throw new Error('Authentication required. Please sign in to access this feature.');
    }
    return {
      Authorization: `Bearer ${token}`
    };
  } catch (err: any) {
    if (err.message?.includes('Authentication required')) {
      throw err;
    }
    throw new Error('Authentication session error. Please sign in again.');
  }
}

export const apiClient = {
  async uploadDocument(file: File): Promise<DocumentExtractResponse> {
    const formData = new FormData();
    formData.append('file', file);

    const headers = await getAuthHeaders();
    const url = `${getApiBaseUrl()}/documents/upload`;

    try {
      // Note: Do NOT manually specify 'Content-Type': 'multipart/form-data'.
      // Axios and the browser automatically set the correct boundary delimiter for FormData.
      const response = await axios.post<DocumentExtractResponse>(
        url,
        formData,
        {
          headers: {
            ...headers,
          },
          timeout: API_WAKE_TIMEOUT_MS, // Tolerates Render Free cold start + document parsing
        }
      );
      return response.data;
    } catch (err: any) {
      console.error(`[API Client] Document upload failed to ${url}:`, err.message, err.response?.data || err);
      throw err;
    }
  },

  async analyzeContract(
    fileName: string, 
    extractedText: string, 
    retainAudit: boolean = true,
    workspaceId?: string
  ): Promise<ContractAnalysisResponse> {
    const headers = await getAuthHeaders();
    const url = `${getApiBaseUrl()}/contract/analyze`;

    const payload: any = {
      file_name: fileName,
      extracted_text: extractedText,
      retain_audit: retainAudit,
    };
    if (workspaceId) {
      payload.workspace_id = workspaceId;
    }

    try {
      const response = await axios.post<ContractAnalysisResponse>(
        url,
        payload,
        { headers, timeout: 120000 }
      );
      return response.data;
    } catch (err: any) {
      console.error(`[API Client] Direct analysis failed to ${url}:`, err.message, err.response?.data || err);
      throw err;
    }
  },

  async submitAnalysisJob(
    fileName: string,
    extractedText: string,
    retainAudit: boolean = true,
    workspaceId?: string
  ): Promise<{
    job_id: string;
    audit_reservation_id: string;
    tier: string;
    status: string;
    usage_after_reservation: number;
    tier_limit: number;
  }> {
    const headers = await getAuthHeaders();
    const url = `${getApiBaseUrl()}/jobs/submit`;

    const payload: any = {
      file_name: fileName,
      extracted_text: extractedText,
      retain_audit: retainAudit,
    };
    if (workspaceId) {
      payload.workspace_id = workspaceId;
    }

    try {
      const response = await axios.post(
        url,
        payload,
        { headers, timeout: API_WAKE_TIMEOUT_MS }
      );
      return response.data;
    } catch (err: any) {
      console.error(`[API Client] Job submission failed to ${url}:`, err.message, err.response?.data || err);
      throw err;
    }
  },

  async getJobStatus(jobId: string): Promise<{
    id: string;
    file_name: string;
    status: 'queued' | 'processing' | 'completed' | 'failed' | 'cancelled';
    progress_percent: number;
    stage_message: string;
    report_id?: string;
    error_message?: string;
    result?: any;
  }> {
    const headers = await getAuthHeaders();
    const url = `${getApiBaseUrl()}/jobs/${jobId}`;

    try {
      const response = await axios.get(
        url,
        { headers, timeout: API_WAKE_TIMEOUT_MS }
      );
      return response.data;
    } catch (err: any) {
      console.error(`[API Client] Job status polling failed to ${url}:`, err.message, err.response?.data || err);
      throw err;
    }
  },

  async chatWithContract(contractText: string, question: string, contractId?: string): Promise<ChatQueryResponse> {
    const headers = await getAuthHeaders();
    const url = `${getApiBaseUrl()}/rag/chat`;

    const payload: any = {
      contract_text: contractText,
      question: question,
    };
    if (contractId) {
      payload.contract_id = contractId;
    }

    try {
      const response = await axios.post<ChatQueryResponse>(
        url,
        payload,
        { headers, timeout: API_WAKE_TIMEOUT_MS }
      );
      return response.data;
    } catch (err: any) {
      console.error(`[API Client] RAG chat query failed to ${url}:`, err.message, err.response?.data || err);
      throw err;
    }
  },

  async exportDocx(reportId: string): Promise<Blob> {
    const headers = await getAuthHeaders();
    const url = `${getApiBaseUrl()}/contract/${reportId}/export-docx`;

    try {
      const response = await axios.get(
        url,
        { 
          headers,
          responseType: 'blob',
          timeout: API_WAKE_TIMEOUT_MS
        }
      );
      return response.data;
    } catch (err: any) {
      if (err.response?.data instanceof Blob) {
        try {
          const text = await err.response.data.text();
          err.response.data = JSON.parse(text);
        } catch {
          // leave Blob intact if not JSON
        }
      }
      console.error(`[API Client] Export DOCX failed to ${url}:`, err.message, err.response?.data || err);
      throw err;
    }
  },

  async getHistory(): Promise<any[]> {
    const headers = await getAuthHeaders();
    const url = `${getApiBaseUrl()}/contract/my-reports`;

    try {
      const response = await axios.get<any[]>(
        url,
        { headers, timeout: API_WAKE_TIMEOUT_MS }
      );
      return response.data;
    } catch (err: any) {
      console.error(`[API Client] Fetch history failed to ${url}:`, err.message, err.response?.data || err);
      throw err;
    }
  },

  async deleteReport(reportId: string): Promise<void> {
    const headers = await getAuthHeaders();
    const url = `${getApiBaseUrl()}/contract/${reportId}`;

    try {
      await axios.delete(
        url,
        { headers, timeout: API_WAKE_TIMEOUT_MS }
      );
    } catch (err: any) {
      console.error(`[API Client] Delete report failed to ${url}:`, err.message, err.response?.data || err);
      throw err;
    }
  },

  async deleteAccount(): Promise<void> {
    const headers = await getAuthHeaders();
    const url = `${getApiBaseUrl()}/contract/delete-account`;

    try {
      await axios.delete(
        url,
        { headers, timeout: API_WAKE_TIMEOUT_MS }
      );
    } catch (err: any) {
      console.error(`[API Client] Delete account failed to ${url}:`, err.message, err.response?.data || err);
      throw err;
    }
  },

  async createRazorpayOrder(planTier: 'solo' | 'team'): Promise<{
    purchase_id: string;
    order_id: string;
    amount: number;
    currency: string;
    key_id: string;
  }> {
    const headers = await getAuthHeaders();
    const url = `${getApiBaseUrl()}/payments/razorpay/create-order`;

    try {
      const response = await axios.post(
        url,
        { plan_tier: planTier },
        { headers, timeout: API_WAKE_TIMEOUT_MS }
      );
      return response.data;
    } catch (err: any) {
      console.error(`[API Client] Create Razorpay order failed to ${url}:`, err.message, err.response?.data || err);
      throw err;
    }
  },

  async verifyRazorpayCheckout(data: {
    purchase_id: string;
    razorpay_order_id: string;
    razorpay_payment_id: string;
    razorpay_signature: string;
  }): Promise<{
    success: boolean;
    status: string;
    plan_tier?: string;
    message?: string;
  }> {
    const headers = await getAuthHeaders();
    const url = `${getApiBaseUrl()}/payments/razorpay/verify-checkout`;

    try {
      const response = await axios.post(
        url,
        data,
        { headers, timeout: API_WAKE_TIMEOUT_MS }
      );
      return response.data;
    } catch (err: any) {
      console.error(`[API Client] Verify checkout failed to ${url}:`, err.message, err.response?.data || err);
      throw err;
    }
  },
};
